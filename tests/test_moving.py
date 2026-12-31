import io, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PIL import Image
from hugmesh_discord_bridge import moving


def png(frames, side=40, **more):
    out = io.BytesIO()
    pics = [Image.new("RGBA", (side, side), (0, 0, 0, 0)) for _ in range(frames)]
    for i, p in enumerate(pics):
        p.paste((250, 20 * i, 0, 255), (5 + i, 5, 25 + i, 25))
    pics[0].save(out, "PNG", **({"save_all": True, "append_images": pics[1:], "duration": 120, "loop": 0} if frames > 1 else {}), **more)
    return out.getvalue()


class Moving(unittest.TestCase):
    def test_a_moving_png_becomes_a_gif_that_moves_alike(self):
        name, gif = moving.for_discord("wink.png", png(4), 10**6)
        self.assertEqual((name, gif[:6]), ("wink.gif", b"GIF89a"))
        with Image.open(io.BytesIO(gif)) as im:
            self.assertEqual((im.n_frames, im.size, im.info["duration"], im.info["loop"]), (4, (40, 40), 120, 0))
            im.seek(3)
            last = im.convert("RGBA")
        self.assertEqual(last.getpixel((0, 0))[3], 0)            # still see-through
        self.assertEqual(last.getpixel((6, 10))[3], 0)           # nothing left over from the first picture
        self.assertEqual(last.getpixel((15, 10)), (250, 60, 0, 255))

    def test_everything_else_goes_out_as_it_is(self):
        for name, data in (("a.png", png(1)), ("a.pdf", b"%PDF acTL"), ("a.png", b""), ("a.png", b"\x89PNG\r\n\x1a\nacTLIDAT"),
                           ("a.png", png(4)[:120])):
            self.assertEqual(moving.for_discord(name, data, 10**6), (name, data))

    def test_one_that_is_too_large_is_made_smaller_or_left(self):
        big = png(4, 400)
        name, gif = moving.for_discord("a.png", big, 10**6)
        with Image.open(io.BytesIO(gif)) as im: self.assertEqual(im.size, (320, 320))
        self.assertEqual(moving.for_discord("a.png", big, 100), ("a.png", big))
        limit, moving.MAX_PIXELS = moving.MAX_PIXELS, 1000
        try: self.assertEqual(moving.for_discord("a.png", big, 10**6), ("a.png", big))
        finally: moving.MAX_PIXELS = limit


if __name__ == "__main__":
    unittest.main()
