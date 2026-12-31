"""Discord plays a GIF, but shows only the first picture of a moving PNG, which is what our character makers save."""
import io
import sys

MAX_PIXELS = 60_000_000          # all frames together; a 320 x 320 sticker with 32 frames has 3 million
SIDES = (320, 240, 160)


def is_moving_png(data):
    """True for a PNG whose animation note comes before its first picture data, as the format demands."""
    return data[:8] == b"\x89PNG\r\n\x1a\n" and 0 < data.find(b"acTL") < (data.find(b"IDAT") % (len(data) + 1))


def for_discord(name, data, limit):
    """(name, bytes) to send: a moving PNG as a GIF, anything else, or one that cannot be turned, as it is."""
    if not is_moving_png(data):
        return name, data
    try:
        gif = _gif(data, limit)
    except Exception as e:      # a damaged or strange picture still goes out, as a still
        print(f"hugmesh-discord-bridge: a moving picture was sent as a still: {type(e).__name__}: {e}", file=sys.stderr)
        gif = None
    return (name.removesuffix(".png").removesuffix(".apng") + ".gif", gif) if gif else (name, data)


def _gif(data, limit):
    from PIL import Image, ImageSequence
    with Image.open(io.BytesIO(data), formats=("PNG",)) as im:
        if im.width * im.height * getattr(im, "n_frames", 1) > MAX_PIXELS:
            raise ValueError("too large")
        frames, times = [], []
        for f in ImageSequence.Iterator(im):
            times.append(max(20, round(f.info.get("duration", 100) / 10) * 10))      # a GIF counts in 1/100 s
            frames.append(f.convert("RGBA"))
    for side in SIDES:
        out = io.BytesIO()
        small = [_flat(f, side) for f in frames]
        small[0].save(out, "GIF", save_all=True, append_images=small[1:], duration=times, loop=0, disposal=2,
                      transparency=255, optimize=False)
        if out.tell() <= limit:
            return out.getvalue()
    return None


def _flat(frame, side):
    """A frame with 255 colours and one that means "nothing here": a GIF has no half-transparent pixels."""
    from PIL import Image
    frame = frame.copy()
    frame.thumbnail((side, side))
    clear = frame.getchannel("A").point(lambda a: 255 if a < 128 else 0)
    flat = frame.convert("RGB").quantize(255, dither=Image.Dither.NONE)
    flat.paste(255, mask=clear)
    return flat
