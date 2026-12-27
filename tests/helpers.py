import io
from PIL import Image, PngImagePlugin

def make_png(color=(200, 30, 30), text=None) -> bytes:
    """A real PNG. `text` is stored unencrypted inside the file as a comment."""
    info = PngImagePlugin.PngInfo()
    if text:
        info.add_text('Comment', text)
    buffer = io.BytesIO()
    Image.new('RGB', (32, 32), color).save(buffer, format='PNG', pnginfo=info)
    return buffer.getvalue()

def make_jpeg(color=(200, 30, 30)) -> bytes:
    """A real JPEG."""
    buffer = io.BytesIO()
    Image.new('RGB', (32, 32), color).save(buffer, format='JPEG')
    return buffer.getvalue()
