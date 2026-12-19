export type PreparedImage = {
  base64: string;
  mimeType: 'image/jpeg';
  previewUrl: string;
};

const MAX_INPUT_FILE_BYTES = 12_000_000;
const MAX_OUTPUT_BYTES = 4_000_000;
const MAX_IMAGE_SIDE = 1600;

function approximateBase64Bytes(value: string): number {
  return Math.floor(value.length * 3 / 4);
}

async function loadBitmap(file: File): Promise<ImageBitmap | HTMLImageElement> {
  if (typeof createImageBitmap === 'function') {
    try {
      return await createImageBitmap(file, { imageOrientation: 'from-image' });
    } catch {
      try {
        return await createImageBitmap(file);
      } catch {
        // Fall through to the traditional image decoder.
      }
    }
  }
  const url = URL.createObjectURL(file);
  try {
    return await new Promise<HTMLImageElement>((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(image);
      image.onerror = () => reject(new Error('Could not read the selected image.'));
      image.src = url;
    });
  } finally {
    URL.revokeObjectURL(url);
  }
}

function drawToCanvas(source: ImageBitmap | HTMLImageElement, maxSide: number): HTMLCanvasElement {
  const width = source instanceof HTMLImageElement ? source.naturalWidth : source.width;
  const height = source instanceof HTMLImageElement ? source.naturalHeight : source.height;
  if (!width || !height) throw new Error('The selected image is empty.');
  const scale = Math.min(1, maxSide / Math.max(width, height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const context = canvas.getContext('2d');
  if (!context) throw new Error('This browser cannot process images.');
  context.drawImage(source as CanvasImageSource, 0, 0, canvas.width, canvas.height);
  return canvas;
}

export async function prepareImageForUpload(file: File): Promise<PreparedImage> {
  if (!file.type.startsWith('image/')) throw new Error('Please select an image file.');
  if (file.size > MAX_INPUT_FILE_BYTES) throw new Error('Please select an image smaller than 12 MB.');
  const bitmap = await loadBitmap(file);
  try {
    let canvas = drawToCanvas(bitmap, MAX_IMAGE_SIDE);
    let dataUrl = canvas.toDataURL('image/jpeg', 0.82);
    let base64 = dataUrl.split(',')[1] ?? '';
    if (approximateBase64Bytes(base64) > MAX_OUTPUT_BYTES) {
      dataUrl = canvas.toDataURL('image/jpeg', 0.62);
      base64 = dataUrl.split(',')[1] ?? '';
    }
    if (approximateBase64Bytes(base64) > MAX_OUTPUT_BYTES) {
      canvas = drawToCanvas(bitmap, 1280);
      dataUrl = canvas.toDataURL('image/jpeg', 0.62);
      base64 = dataUrl.split(',')[1] ?? '';
    }
    if (!base64 || approximateBase64Bytes(base64) > MAX_OUTPUT_BYTES) {
      throw new Error('The selected image is still too large after processing. Please try a clearer, smaller photo.');
    }
    return { base64, mimeType: 'image/jpeg', previewUrl: dataUrl };
  } finally {
    if (bitmap instanceof ImageBitmap) bitmap.close?.();
  }
}
