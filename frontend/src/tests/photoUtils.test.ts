import { afterEach, describe, expect, it, vi } from 'vitest';
import { prepareImageForUpload } from '../features/lookup/photoUtils';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('prepareImageForUpload', () => {
  it('re-encodes a selected image to a bounded JPEG', async () => {
    class FakeBitmap {
      width = 4000;
      height = 3000;
      close = vi.fn();
    }
    const bitmap = new FakeBitmap();
    vi.stubGlobal('ImageBitmap', FakeBitmap);
    vi.stubGlobal('createImageBitmap', vi.fn(async () => bitmap));
    const drawImage = vi.fn();
    const toDataURL = vi.fn(() => 'data:image/jpeg;base64,aGVsbG8=');
    const canvas = {
      width: 0,
      height: 0,
      getContext: vi.fn(() => ({ drawImage })),
      toDataURL,
    };
    const originalCreateElement = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation(((tagName: string) => (
      tagName === 'canvas' ? canvas : originalCreateElement(tagName)
    )) as typeof document.createElement);

    const result = await prepareImageForUpload(new File(['image'], 'package.png', { type: 'image/png' }));

    expect(canvas.width).toBe(1600);
    expect(canvas.height).toBe(1200);
    expect(drawImage).toHaveBeenCalledTimes(1);
    expect(toDataURL).toHaveBeenCalledWith('image/jpeg', 0.82);
    expect(result).toEqual({
      base64: 'aGVsbG8=',
      mimeType: 'image/jpeg',
      previewUrl: 'data:image/jpeg;base64,aGVsbG8=',
    });
    expect(bitmap.close).toHaveBeenCalledTimes(1);
  });

  it('rejects non-image and oversized input before decoding', async () => {
    await expect(prepareImageForUpload(new File(['text'], 'notes.txt', { type: 'text/plain' })))
      .rejects.toThrow(/select an image file/i);

    const large = new File(['image'], 'large.jpg', { type: 'image/jpeg' });
    Object.defineProperty(large, 'size', { value: 12_000_001 });
    await expect(prepareImageForUpload(large)).rejects.toThrow(/smaller than 12 MB/i);
  });
});
