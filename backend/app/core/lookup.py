import asyncio
import re
from typing import Any, Callable, Optional, Union

from app.api.schemas import LookupResponse, SourceStatus, Sources
from app.config import Settings
from app.core.citations import build_citations, eligible_ranked, filter_selected_evidence, render_selected_evidence
from app.core.constraints import asks_about_drug_pair, unsupported_record_constraint
from app.core.evidence import normalize_records
from app.core.medication import clean_medication_name, normalize_medication
from app.core.relevance import asks_unsupported_recall_quantity, is_outside_scope_question, is_personal_medical_decision, rank_local_passages
from app.core.selection_tokens import issue_selection_token, verify_selection_token
from app.core.topics import requested_topics, required_substance_terms, unanswered_topics
from app.integrations.fireworks import FireworksClient, FireworksError
from app.integrations.openfda import FDAResult, OpenFDAClient, OpenFDAError

SAFETY_NOTICE = (
    "Informational lookup only — not medical advice or FDA endorsement. Capped OpenFDA results may not reflect "
    "your exact product package or complete recall history. Always consult a licensed pharmacist or physician."
)
NO_MATCHES_NOTICE = (
    "No matching records in this OpenFDA search does not confirm that a medication is safe or that no recall exists."
)
SELECTION_INVALID_MESSAGE = "Your medication choice no longer matches this question. Run the question again and choose from the current options."
_QUERY_WORDS = re.compile(r"[^\W_]+", re.UNICODE)


class LookupService:
    def __init__(self, openfda: OpenFDAClient, fireworks: FireworksClient, settings: Settings,
                 semaphore: Optional[asyncio.Semaphore] = None):
        self.openfda, self.fireworks, self.settings = openfda, fireworks, settings
        self.semaphore = semaphore

    def _token_secret(self) -> Optional[str]:
        configured = self.settings.selection_token_secret
        return configured.get_secret_value() if configured else None

    def _remaining(self, deadline: float) -> float:
        return max(0.0, deadline - asyncio.get_running_loop().time())

    async def _with_capacity(self, operation: Callable[[float], Any]) -> LookupResponse:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.lookup_timeout_seconds
        acquired = False
        if self.semaphore is not None:
            try:
                await asyncio.wait_for(self.semaphore.acquire(), timeout=self._remaining(deadline))
                acquired = True
            except asyncio.TimeoutError:
                return LookupResponse(state="failed", code="LOOKUP_CAPACITY_TIMEOUT",
                    message="SafeCite is handling its maximum number of live lookups. Please retry shortly.", sources=self._blank_sources())
        try:
            return await operation(deadline)
        finally:
            if acquired:
                self.semaphore.release()

    async def lookup(self, query: str, selected_medication: Optional[str] = None,
                     selection_token: Optional[str] = None, include_raw: bool = True) -> LookupResponse:
        return await self._with_capacity(
            lambda deadline: self._lookup(query, selected_medication, selection_token, deadline, include_raw))

    async def lookup_evidence(self, medication_name: str, include_raw: bool = True) -> LookupResponse:
        return await self._with_capacity(lambda deadline: self._lookup_fda(medication_name, None, deadline, include_raw))

    async def _lookup(self, query: str, selected_medication: Optional[str], selection_token: Optional[str],
                      deadline: float, include_raw: bool = True) -> LookupResponse:
        blank_sources = self._blank_sources()
        if is_outside_scope_question(query):
            personal_decision = is_personal_medical_decision(query)
            return LookupResponse(state="unsupported_query",
                code="PERSONAL_MEDICAL_ADVICE" if personal_decision else "UNSUPPORTED_QUERY",
                message=("SafeCite cannot advise whether to start, stop, change, or take a medication dose. Please consult a licensed physician or pharmacist."
                         if personal_decision else "SafeCite provides FDA recall and labeling records, not pricing or purchase information."),
                safety_notice=SAFETY_NOTICE if personal_decision else None, sources=blank_sources)
        if asks_unsupported_recall_quantity(query):
            return LookupResponse(state="unsupported_query", code="UNSUPPORTED_RECALL_QUANTITY",
                message="The available OpenFDA recall records do not reliably report the number of affected tablets. SafeCite cannot answer a quantity-specific recall question.",
                sources=blank_sources)
        constraint = unsupported_record_constraint(query)
        if constraint:
            return LookupResponse(state="unsupported_query", code="UNSUPPORTED_RECORD_CONSTRAINT",
                message=f"SafeCite cannot verify a {constraint} constraint in this lookup. Search by medication name for general FDA records.",
                sources=blank_sources)
        if asks_about_drug_pair(query):
            return self._unsupported_drug_pair(blank_sources)
        if selection_token and selected_medication is None:
            return self._invalid_selection(blank_sources)

        if selected_medication is not None:
            try:
                selected_name = clean_medication_name(selected_medication)
            except ValueError:
                return self._invalid_selection(blank_sources)
            if not selection_token or not verify_selection_token(selection_token, query, selected_name, self._token_secret()):
                return self._invalid_selection(blank_sources)
            return await self._lookup_fda(selected_name, query, deadline, include_raw)

        intent = await self._extract(query, deadline)
        if isinstance(intent, LookupResponse):
            return intent
        if not intent.is_medication_query:
            return LookupResponse(state="unsupported_query", code="UNSUPPORTED_QUERY",
                message="SafeCite can look up FDA drug recalls and labeling. Please enter a medication question.", sources=blank_sources)
        if intent.needs_clarification:
            unique_candidates = list(dict.fromkeys(intent.candidates))
            explicit_candidates = [candidate for candidate in unique_candidates
                                   if self._query_mentions_medication(query, candidate)]
            if len(explicit_candidates) > 1:
                return self._unsupported_multiple_medications(blank_sources)
            if not unique_candidates:
                message = ("SafeCite could not identify a medication to look up. Try the generic or brand name, "
                           "or use Search by medication name.")
                return self._clarification(query, (), "MEDICATION_NOT_IDENTIFIED", message, blank_sources)
            if len(unique_candidates) == 1 and explicit_candidates:
                candidate = explicit_candidates[0]
                message = f"Confirm that you want SafeCite to search FDA records for {candidate}."
                return self._clarification(query, unique_candidates, "MEDICATION_CONFIRMATION_REQUIRED", message, blank_sources)
            message = "Which medication did you mean?"
            return self._clarification(query, unique_candidates, "AMBIGUOUS_MEDICATION_QUERY", message, blank_sources)
        if not intent.medication_name:
            return LookupResponse(state="failed", code="MEDICATION_NOT_IDENTIFIED",
                message="SafeCite could not identify one medication. Please rephrase the query.", sources=blank_sources)
        medication_name = clean_medication_name(intent.medication_name)
        if not self._query_mentions_medication(query, medication_name):
            message = f"The medication name detected was {medication_name}. Confirm it before SafeCite searches FDA records."
            return self._clarification(query, [medication_name], "MEDICATION_CONFIRMATION_REQUIRED", message, blank_sources)
        return await self._lookup_fda(medication_name, query, deadline, include_raw)

    async def _extract(self, query: str, deadline: float):
        remaining = self._remaining(deadline)
        if remaining <= 0:
            return LookupResponse(state="failed", code="MEDICATION_EXTRACTION_TIMEOUT",
                message="The lookup time budget expired before medication extraction completed.", sources=self._blank_sources())
        try:
            return await asyncio.wait_for(self.fireworks.extract_medication(query), timeout=remaining)
        except asyncio.TimeoutError:
            return LookupResponse(state="failed", code="MEDICATION_EXTRACTION_TIMEOUT",
                message="Medication extraction exceeded the lookup time budget. Please retry.", sources=self._blank_sources())
        except FireworksError as exc:
            return LookupResponse(state="failed", code=exc.code,
                message=f"{exc}. Search by medication name to find FDA records directly.", sources=self._blank_sources())

    def _clarification(self, query: str, candidates: Union[list[str], tuple[str, ...]], code: str,
                       message: str, sources: Sources) -> LookupResponse:
        clean_candidates = list(dict.fromkeys(clean_medication_name(candidate) for candidate in candidates))[:5]
        token = None
        if clean_candidates:
            token = issue_selection_token(query, clean_candidates, self._token_secret(), self.settings.selection_token_ttl_seconds)
        return LookupResponse(state="needs_clarification", code=code, message=message,
            clarification_message=message, candidates=clean_candidates, selection_token=token, sources=sources)

    @staticmethod
    def _invalid_selection(sources: Sources) -> LookupResponse:
        return LookupResponse(state="needs_clarification", code="MEDICATION_SELECTION_INVALID",
            message=SELECTION_INVALID_MESSAGE, clarification_message=SELECTION_INVALID_MESSAGE, sources=sources)

    @staticmethod
    def _unsupported_drug_pair(sources: Sources) -> LookupResponse:
        return LookupResponse(state="unsupported_query", code="UNSUPPORTED_DRUG_PAIR",
            message="SafeCite can find general interaction passages for one medication. It cannot verify interactions between two specific drugs.",
            sources=sources)

    @staticmethod
    def _unsupported_multiple_medications(sources: Sources) -> LookupResponse:
        return LookupResponse(state="unsupported_query", code="UNSUPPORTED_MULTIPLE_MEDICATIONS",
            message="SafeCite can look up one medication at a time and cannot compare or combine medicines. Please ask separately about each medication.",
            sources=sources)

    @staticmethod
    def _query_mentions_medication(query: str, medication: str) -> bool:
        normalize = lambda value: " ".join(_QUERY_WORDS.findall(value.casefold()))
        query_words, medication_words = normalize(query), normalize(medication)
        return bool(medication_words and f" {medication_words} " in f" {query_words} ")

    @staticmethod
    def _blank_sources() -> Sources:
        return Sources(recalls=SourceStatus(status="not_requested"), labels=SourceStatus(status="not_requested"))

    async def _lookup_fda(self, medication_name: str, query: Optional[str], deadline: float,
                          include_raw: bool = True) -> LookupResponse:
        response = await self._lookup_fda_internal(medication_name, query, deadline, include_raw)
        response.resolved_medication = medication_name
        response.retrieved_record_count = len(response.records)
        return response

    async def _retrieve_sources(self, medication: str, deadline: float) -> list[Any]:
        sources = ("recalls", "labels")
        timeouts = [
            OpenFDAError(f"OPENFDA_{source.upper()}_LOOKUP_TIMEOUT", "OpenFDA source exceeded the overall lookup time budget")
            for source in sources
        ]
        remaining = self._remaining(deadline)
        if remaining <= 0:
            return timeouts

        tasks = [asyncio.create_task(self.openfda.search(source, medication)) for source in sources]
        try:
            done, _ = await asyncio.wait(tasks, timeout=remaining)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        return [outcome if task in done else timeout for task, outcome, timeout in zip(tasks, outcomes, timeouts)]

    async def _lookup_fda_internal(self, medication_name: str, query: Optional[str], deadline: float,
                                   include_raw: bool = True) -> LookupResponse:
        medication = normalize_medication(medication_name)
        results = await self._retrieve_sources(medication, deadline)
        recall_result = results[0] if isinstance(results[0], FDAResult) else None
        label_result = results[1] if isinstance(results[1], FDAResult) else None
        sources = Sources(recalls=self._source_status(recall_result, results[0]), labels=self._source_status(label_result, results[1]))
        failures = [index for index, result in enumerate(results) if isinstance(result, Exception)]
        if len(failures) == 2:
            return LookupResponse(state="failed", code="OPENFDA_BOTH_FAILED",
                message="FDA data is temporarily unavailable or the lookup time budget expired. Please try again.", sources=sources)
        if recall_result is not None and label_result is not None and not recall_result.records and not label_result.records:
            message = (
                "OpenFDA returned no matching recall or label records for that medication name. Check the spelling or try Ask a question. This does not confirm the medication is safe or that no recall exists."
                if query is None else
                "OpenFDA returned no matching recall or label records for this search term. This does not confirm the medication is safe or that no recall exists."
            )
            return LookupResponse(state="no_matches", code="NO_FDA_MATCHES", message=message,
                sources=sources, warnings=[NO_MATCHES_NOTICE])

        records, chunks, warnings = normalize_records(
            recall_result, label_result, medication_name, include_chunks=query is not None, include_raw=include_raw)
        threshold = None if self.settings.uses_local_ranking else self.settings.rerank_threshold
        if failures:
            for index in failures:
                warnings.append(f"The OpenFDA {'recall' if index == 0 else 'label'} source was unavailable; this result may be incomplete.")
        if (recall_result and recall_result.total_count and recall_result.total_count > 5) or (label_result and label_result.total_count and label_result.total_count > 3):
            warnings.append("OpenFDA results are capped (up to 5 recalls and 3 labels); this is not an exhaustive history.")
        if failures and not (recall_result and recall_result.records) and not (label_result and label_result.records):
            return LookupResponse(state="partial", code="PARTIAL_SOURCE_FAILURE",
                message="An FDA source was unavailable and the available source had no matching records. Results may be incomplete.",
                sources=sources, warnings=warnings)
        if not records or (query is not None and not chunks):
            return LookupResponse(state="insufficient_confidence", code="INSUFFICIENT_EVIDENCE",
                message="No FDA evidence with a valid source identifier and usable content was available.",
                refusal_reason="No citation-eligible FDA evidence was available.", threshold=threshold if query is not None else None,
                sources=sources, records=records, warnings=warnings)
        if query is None:
            return LookupResponse(state="partial" if failures else "evidence_only", code="PARTIAL_SOURCE_FAILURE" if failures else None,
                message="Matching FDA records are available to inspect.", safety_notice=SAFETY_NOTICE,
                sources=sources, records=records, warnings=warnings)

        topic_candidates = rank_local_passages(query, medication_name, chunks)
        topic_labels = [topic.label for topic in requested_topics(query)]
        if not topic_candidates:
            return LookupResponse(state="insufficient_confidence", code="INSUFFICIENT_EVIDENCE",
                message="No retrieved FDA passages matched the supported topics in this question. FDA records are available to inspect.",
                refusal_reason="No FDA passage matched a supported topic.", threshold=threshold, safety_notice=SAFETY_NOTICE,
                sources=sources, records=records, warnings=warnings, requested_topics=topic_labels)

        async def rank_and_select():
            if threshold is None:
                eligible = topic_candidates
                top_score = None
            else:
                reranked = await self.fireworks.rerank(query, [item["chunk"]["text"] for item in topic_candidates])
                ranked = [{"chunk": topic_candidates[index]["chunk"], "score": score} for index, score in reranked]
                top_score = max((item["score"] for item in ranked), default=None)
                eligible = eligible_ranked(ranked, threshold)
            if not eligible:
                return top_score, eligible, None, []
            citations, generation_evidence = build_citations(eligible)
            markers = await self.fireworks.select_passages(query, medication_name, generation_evidence)
            answer, selected_citations = render_selected_evidence(markers, citations, generation_evidence)
            required_terms = required_substance_terms(query)
            if required_terms:
                answer, selected_citations = filter_selected_evidence(selected_citations, required_terms)
            return top_score, eligible, answer, selected_citations

        remaining = self._remaining(deadline)
        selection_budget = min(self.settings.passage_selection_timeout_seconds, remaining)
        try:
            if selection_budget <= 0:
                raise asyncio.TimeoutError()
            top_score, eligible, answer, selected_citations = await asyncio.wait_for(rank_and_select(), timeout=selection_budget)
        except asyncio.TimeoutError:
            code = "PASSAGE_SELECTION_TIMEOUT" if remaining >= self.settings.passage_selection_timeout_seconds else "LOOKUP_TIMEOUT"
            return LookupResponse(state="evidence_only", code=code,
                message="Passage selection exceeded the lookup time budget. FDA records retrieved for this search are shown below without a generated answer.",
                safety_notice=SAFETY_NOTICE, sources=sources, records=records, warnings=warnings, requested_topics=topic_labels)
        except FireworksError as exc:
            return LookupResponse(state="evidence_only", code=exc.code, message=f"{exc}. FDA records are available to inspect.",
                safety_notice=SAFETY_NOTICE, sources=sources, records=records, warnings=warnings, requested_topics=topic_labels)
        except ValueError:
            return LookupResponse(state="evidence_only", code="ANSWER_VALIDATION_FAILED",
                message="The selected passages did not resolve to FDA evidence. FDA records are available to inspect.",
                safety_notice=SAFETY_NOTICE, sources=sources, records=records, warnings=warnings, requested_topics=topic_labels)
        if not eligible:
            reason = "No FDA passage met the relevance threshold." if threshold is not None else "No retrieved FDA passage matched the question."
            return LookupResponse(state="insufficient_confidence", code="INSUFFICIENT_CONFIDENCE",
                message=f"{reason} FDA records are available to inspect.", refusal_reason=reason, top_score=top_score,
                threshold=threshold, safety_notice=SAFETY_NOTICE, sources=sources, records=records, warnings=warnings,
                requested_topics=topic_labels)
        if not selected_citations:
            return LookupResponse(state="insufficient_confidence", code="INSUFFICIENT_EVIDENCE",
                message="No selected FDA passage addressed the question. FDA records are available to inspect.",
                safety_notice=SAFETY_NOTICE, sources=sources, records=records, warnings=warnings, requested_topics=topic_labels)

        missing = unanswered_topics(query, selected_citations)
        if missing:
            warnings.append("The selected passages do not address: " + ", ".join(missing) + ". Uncited FDA records remain available for inspection.")
        state = "partial" if failures or missing else "answered"
        message = "The answer is incomplete for the requested topics; inspect the retrieved FDA records for the unanswered parts." if missing else None
        return LookupResponse(state=state, code="PARTIAL_SOURCE_FAILURE" if failures else ("INCOMPLETE_TOPIC_COVERAGE" if missing else None),
            answer_markdown=answer, safety_notice=SAFETY_NOTICE, message=message, top_score=top_score,
            threshold=threshold, citations=selected_citations, sources=sources, records=records, warnings=warnings,
            requested_topics=topic_labels, unanswered_topics=missing)

    @staticmethod
    def _source_status(result: Optional[FDAResult], outcome: Any) -> SourceStatus:
        if result:
            return SourceStatus(status="success" if result.records else "no_matches", displayed_count=len(result.records),
                total_count=result.total_count, fetched_at=result.fetched_at, last_updated=result.last_updated, cached=result.cache_hit)
        code = outcome.code if isinstance(outcome, OpenFDAError) else "OPENFDA_SOURCE_FAILED"
        return SourceStatus(status="failed", error_code=code)
