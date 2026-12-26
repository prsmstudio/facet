from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from facet.cards import (
    CARD_PRESETS,
    DEFAULT_CARD_LOOK,
    LEGACY_HOTFIXES,
    CardLook,
    card_logo_bounds,
    legacy_hotfix_for,
    look_from_bg_spec,
    parse_bg_spec,
    prepare_logo,
    render_card,
    save_card,
)

LEGACY_SPECS = [
    "transparent",
    "151515",
    "linear:151515:282828:45",
    "radial:24242c:0f0f13:0.35:0.35",
    "dual:2d1d2d:231a3a:0e0914:0.3:0.5:0.7:0.5",
]


def _logo(
    size: tuple[int, int] = (200, 100),
    *,
    color: tuple[int, int, int, int] = (255, 255, 255, 255),
    box: tuple[int, int, int, int] | None = None,
) -> Image.Image:
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    if box is None:
        box = (0, 0, size[0] - 1, size[1] - 1)
    ImageDraw.Draw(img).rectangle(box, fill=color)
    return img


class CardLookTests(unittest.TestCase):
    def test_defaults_and_recipe_serialisation(self) -> None:
        look = CardLook()
        self.assertEqual(look.aspect, "landscape")
        self.assertEqual(look.bg_type, "linear")
        self.assertEqual(look.format, "png")
        self.assertEqual(look.logical_size, (1920, 1080))
        self.assertEqual(DEFAULT_CARD_LOOK, look.to_dict())
        self.assertEqual(look.bg_spec, "linear:151515:282828:45")
        self.assertEqual(
            look.recipe("Twilight copy"),
            {"name": "Twilight copy", **look.to_dict(), "bg_spec": "linear:151515:282828:45"},
        )
        self.assertEqual(look.legacy_bg_name, "linear_151515_282828_45")

        parsed = CardLook.from_dict({"aspect": "portrait", "unknown": "ignored", "solid_color": "#ABCDEF"})
        self.assertEqual(parsed.aspect, "portrait")
        self.assertEqual(parsed.solid_color, "#abcdef")
        self.assertEqual(parsed.offset_x, 0)

    def test_validation(self) -> None:
        for kwargs in (
            {"aspect": "ultrawide"},
            {"bg_type": "noise"},
            {"format": "webp"},
            {"solid_color": "#12345"},
            {"solid_color": "not-a-colour"},
            {"bg_type": "transparent", "format": "jpg"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                CardLook(**kwargs)

        # jpeg normalises to jpg for opaque cards.
        self.assertEqual(CardLook(format="jpeg").format, "jpg")
        self.assertEqual(CardLook(format=".JPG").format, "jpg")
        # An opaque card may still be saved as JPEG.
        self.assertEqual(CardLook(bg_type="solid", format="jpg").format, "jpg")

    def test_legacy_bg_specs_round_trip(self) -> None:
        for spec in LEGACY_SPECS:
            with self.subTest(spec=spec):
                self.assertEqual(look_from_bg_spec(spec).bg_spec, spec)
                self.assertEqual(parse_bg_spec(spec)["bg_type"], look_from_bg_spec(spec).bg_type)

        # None / blank means transparent, matching logo_cards.py.
        self.assertEqual(parse_bg_spec(None), {"bg_type": "transparent"})
        self.assertEqual(parse_bg_spec("  "), {"bg_type": "transparent"})

        # Legacy two-colour fallback becomes a top-to-bottom linear gradient.
        vertical = look_from_bg_spec("112233:445566")
        self.assertEqual(vertical.bg_type, "linear")
        self.assertEqual(vertical.linear_angle, 90.0)
        self.assertEqual(vertical.linear_from, "#112233")
        self.assertEqual(vertical.linear_to, "#445566")

        # Partial legacy radial defaults to the centre.
        radial = look_from_bg_spec("radial:24242c:0f0f13")
        self.assertEqual((radial.radial_cx, radial.radial_cy), (0.5, 0.5))

        with self.assertRaises(ValueError):
            parse_bg_spec("radial:24242c")
        with self.assertRaises(ValueError):
            parse_bg_spec("plasma:123456")
        with self.assertRaises(ValueError):
            parse_bg_spec("zzzzzz")

    def test_legacy_hotfixes_match_produced_card_names(self) -> None:
        self.assertEqual(legacy_hotfix_for("6_color_1"), {"nudge_x": -15, "nudge_y": -12, "scale_mod": 1.0})
        self.assertEqual(legacy_hotfix_for("6219_white_1"), {"nudge_x": -35, "nudge_y": 0, "scale_mod": 1.0})
        self.assertEqual(legacy_hotfix_for("2552_color_1")["scale_mod"], 1.15)
        self.assertEqual(legacy_hotfix_for("2739_color_1")["scale_mod"], 1.15)
        self.assertEqual(legacy_hotfix_for("1112_color_1")["scale_mod"], 1.15)
        self.assertIsNone(legacy_hotfix_for("1024_color_1"))
        self.assertEqual(set(LEGACY_HOTFIXES), {"card_6_", "card_6219_", "card_2552_", "card_2739_", "card_1112_"})

    def test_builtin_presets_cover_legacy_looks(self) -> None:
        self.assertEqual(
            [preset["id"] for preset in CARD_PRESETS],
            ["twilight", "charcoal", "smoke", "black", "paper", "transparent"],
        )
        by_id = {preset["id"]: preset["look"] for preset in CARD_PRESETS}
        self.assertEqual(CardLook.from_dict(by_id["twilight"]).bg_spec, "linear:151515:282828:45")
        self.assertEqual(CardLook.from_dict(by_id["charcoal"]).bg_spec, "radial:24242c:0f0f13:0.35:0.35")
        self.assertEqual(
            CardLook.from_dict(by_id["smoke"]).bg_spec,
            "dual:2d1d2d:231a3a:0e0914:0.3:0.5:0.7:0.5",
        )
        self.assertEqual(CardLook.from_dict(by_id["black"]).bg_spec, "000000")
        self.assertEqual(CardLook.from_dict(by_id["paper"]).solid_color, "#f3efe6")
        self.assertEqual(CardLook.from_dict(by_id["transparent"]).bg_spec, "transparent")


class CardGeometryTests(unittest.TestCase):
    def test_aspect_sizes_at_1080p_and_4k(self) -> None:
        expected = {
            "landscape": ((1920, 1080), (3840, 2160)),
            "square": ((1080, 1080), (2160, 2160)),
            "portrait": ((1080, 1920), (2160, 3840)),
        }
        logo = _logo()
        for aspect, (hd, uhd) in expected.items():
            look = CardLook(aspect=aspect, bg_type="solid")
            with self.subTest(aspect=aspect):
                self.assertEqual(card_logo_bounds(logo, look, "1080p")["canvas"], {"width": hd[0], "height": hd[1]})
                self.assertEqual(card_logo_bounds(logo, look, "4k")["canvas"], {"width": uhd[0], "height": uhd[1]})
                hd_img = render_card(logo, look, "1080p")
                self.assertEqual(hd_img.size, hd)
                self.assertEqual(hd_img.mode, "RGBA")
        img_4k = render_card(logo, CardLook(aspect="square", bg_type="solid"), "4k")
        self.assertEqual(img_4k.size, (2160, 2160))

    def test_centred_fit_and_offsets(self) -> None:
        logo = _logo((400, 200), color=(255, 255, 255, 255))
        look = CardLook(aspect="square", bg_type="solid", solid_color="#102030", margin=240)
        bounds = card_logo_bounds(logo, look, "1080p")
        # avail = 600 x 600 -> width-limited fit 1.5 -> 600 x 300, centred at 240, 390.
        self.assertEqual(bounds["px"], {"x": 240, "y": 390, "w": 600, "h": 300})
        self.assertAlmostEqual(bounds["cx"], 0.5)
        self.assertAlmostEqual(bounds["cy"], 0.5)
        self.assertAlmostEqual(bounds["w"], 600 / 1080)

        img = render_card(logo, look, "1080p")
        self.assertEqual(img.getpixel((0, 0)), (16, 32, 48, 255))
        self.assertEqual(img.getpixel((1079, 1079)), (16, 32, 48, 255))
        self.assertEqual(img.getpixel((540, 540)), (255, 255, 255, 255))
        self.assertEqual(img.getpixel((240, 390)), (255, 255, 255, 255))
        self.assertEqual(img.getpixel((239, 390)), (16, 32, 48, 255))

        shifted = card_logo_bounds(logo, CardLook(aspect="square", bg_type="solid", offset_x=120, offset_y=-60), "1080p")
        base = card_logo_bounds(logo, look, "1080p")
        self.assertEqual(shifted["px"]["x"] - base["px"]["x"], 120)
        self.assertEqual(shifted["px"]["y"] - base["px"]["y"], -60)
        self.assertEqual(shifted["px"]["w"], base["px"]["w"])
        shifted_img = render_card(logo, CardLook(aspect="square", bg_type="solid", solid_color="#102030", offset_x=120), "1080p")
        # Shifted right: pixel in the left gap is background again.
        self.assertEqual(shifted_img.getpixel((250, 540)), (16, 32, 48, 255))
        self.assertEqual(shifted_img.getpixel((700, 540)), (255, 255, 255, 255))

    def test_margin_scale_and_edge_guard(self) -> None:
        logo = _logo((200, 200))
        base = card_logo_bounds(logo, CardLook(aspect="square", bg_type="solid"), "1080p")
        self.assertEqual(base["px"]["w"], 600)
        bigger = card_logo_bounds(
            logo, CardLook(aspect="square", bg_type="solid", scale=2.0), "1080p"
        )
        # 1200 px would overflow the canvas; the legacy 80 px edge guard clamps it to 1000.
        self.assertEqual(bigger["px"]["w"], 1000)
        self.assertEqual(bigger["px"]["h"], 1000)
        self.assertEqual((bigger["px"]["x"], bigger["px"]["y"]), (40, 40))
        smaller = card_logo_bounds(logo, CardLook(aspect="square", bg_type="solid", scale=0.5), "1080p")
        self.assertEqual(smaller["px"]["w"], 300)
        wide_margin = card_logo_bounds(logo, CardLook(aspect="square", bg_type="solid", margin=400), "1080p")
        self.assertEqual(wide_margin["px"]["w"], 280)
        no_margin = card_logo_bounds(logo, CardLook(aspect="square", bg_type="solid", margin=0), "1080p")
        self.assertEqual(no_margin["px"]["w"], 1000)

    def test_logo_crop_and_opacity(self) -> None:
        padded = _logo((300, 200), box=(50, 20, 249, 179))  # opaque 200 x 160
        cropped = prepare_logo(padded, CardLook(crop=True))
        uncropped = prepare_logo(padded, CardLook(crop=False))
        self.assertEqual(cropped.size, (200, 160))
        self.assertEqual(uncropped.size, (300, 200))

        # 270 x 270 preview; avail 260 px would be clamped to 250 by the 80 px guard (20 at 0.25).
        transparent = CardLook(aspect="square", bg_type="transparent", margin=20, opacity=0.5)
        img = render_card(_logo((200, 200)), transparent, 0.25)
        self.assertEqual(img.mode, "RGBA")
        self.assertEqual(img.getpixel((0, 0))[3], 0)
        self.assertEqual(img.getpixel((135, 135))[3], 128)
        opaque = render_card(_logo((200, 200)), CardLook(aspect="square", bg_type="transparent", margin=20), 0.25)
        self.assertEqual(opaque.getpixel((135, 135))[3], 255)
        self.assertEqual(opaque.getpixel((0, 0))[3], 0)

        zero = render_card(_logo((200, 200)), CardLook(aspect="square", bg_type="transparent", margin=20, opacity=0.0), 0.25)
        self.assertEqual(zero.getchannel("A").getextrema(), (0, 0))


class CardBackgroundTests(unittest.TestCase):
    def test_transparent_and_solid(self) -> None:
        logo = _logo((40, 20), color=(255, 0, 0, 255))
        clear = render_card(logo, CardLook(aspect="landscape", bg_type="transparent"), 400 / 1920)
        self.assertEqual(clear.size, (400, 225))
        self.assertEqual(clear.getpixel((0, 0)), (0, 0, 0, 0))
        self.assertEqual(clear.getpixel((200, 112))[:3], (255, 0, 0))

        solid = render_card(logo, CardLook(aspect="landscape", bg_type="solid", solid_color="#336699"), 400 / 1920)
        self.assertEqual(solid.size, (400, 225))
        self.assertEqual(solid.getpixel((0, 0)), (51, 102, 153, 255))
        self.assertEqual(solid.getpixel((399, 224)), (51, 102, 153, 255))

    def test_linear_gradient_angles(self) -> None:
        logo = _logo((4, 4), color=(1, 2, 3, 255))
        horizontal = render_card(
            logo,
            CardLook(
                aspect="landscape",
                bg_type="linear",
                linear_from="#000000",
                linear_to="#ffffff",
                linear_angle=0,
                opacity=0.0,  # keep the logo transparent so every pixel is pure background
            ),
            0.05,  # 96 x 54 background
        )
        left = horizontal.getpixel((0, 20))[0]
        middle = horizontal.getpixel((48, 20))[0]
        right = horizontal.getpixel((95, 20))[0]
        self.assertLessEqual(left, 2)
        self.assertTrue(120 <= middle <= 135, middle)
        self.assertGreaterEqual(right, 238)
        self.assertEqual(horizontal.getpixel((95, 0))[0], horizontal.getpixel((95, 53))[0])

        vertical = render_card(
            logo,
            CardLook(
                aspect="landscape",
                bg_type="linear",
                linear_from="#000000",
                linear_to="#ffffff",
                linear_angle=90,
                opacity=0.0,
            ),
            0.05,
        )
        top = vertical.getpixel((20, 0))[0]
        bottom = vertical.getpixel((20, 53))[0]
        self.assertLessEqual(top, 2)
        self.assertGreaterEqual(bottom, 235)
        self.assertEqual(vertical.getpixel((0, 53))[0], vertical.getpixel((95, 53))[0])

    def test_radial_matches_legacy_falloff(self) -> None:
        logo = _logo((4, 4), color=(255, 255, 255, 255))
        look = CardLook(
            aspect="landscape",
            bg_type="radial",
            radial_core="#ff0000",
            radial_outer="#0000ff",
            radial_cx=0.5,
            radial_cy=0.5,
            opacity=0.0,
        )
        # 192 x 108 background (resolution scale 0.1).
        width, height = 192, 108
        img = render_card(logo, look, 0.1)
        self.assertEqual(img.size, (width, height))
        self.assertEqual(img.getpixel((96, 54)), (255, 0, 0, 255))
        self.assertEqual(img.getpixel((0, 0)), (0, 0, 255, 255))

        # Check the original (slightly unusual) max-distance formula at an interior pixel.
        px, py = 0.5 * width, 0.5 * height
        max_d = math.sqrt(max(px, width - px) ** 2 + math.sqrt(max(py, height - py) ** 2))
        t = min(1.0, math.sqrt((40 - px) ** 2 + (40 - py) ** 2) / max_d)
        expected = (int(255 * (1 - t)), 0, int(255 * t), 255)
        self.assertEqual(img.getpixel((40, 40)), expected)

        sq = render_card(
            logo,
            CardLook(
                aspect="square",
                bg_type="radial",
                radial_core="#ff0000",
                radial_outer="#0000ff",
                radial_cx=0.5,
                radial_cy=0.5,
                opacity=0.0,
            ),
            20 / 1080,
        )
        self.assertEqual(sq.size, (20, 20))
        px = py = 10.0  # cx * width, cy * height for the 20 x 20 square above
        max_d = math.sqrt(max(px, 20 - px) ** 2 + math.sqrt(max(py, 20 - py) ** 2))
        t = min(1.0, math.sqrt((4 - px) ** 2 + (4 - py) ** 2) / max_d)
        expected = (int(255 * (1 - t)), 0, int(255 * t), 255)
        self.assertEqual(sq.getpixel((4, 4)), expected)

    def test_dual_mesh_matches_legacy_blend(self) -> None:
        logo = _logo((4, 4), color=(255, 255, 255, 255))
        look = CardLook(
            aspect="square",
            bg_type="dual",
            dual_core1="#ff0000",
            dual_core2="#00ff00",
            dual_outer="#0000ff",
            dual_cx1=0.25,
            dual_cy1=0.5,
            dual_cx2=0.75,
            dual_cy2=0.5,
            opacity=0.0,
        )
        img = render_card(logo, look, 20 / 1080)
        self.assertEqual(img.size, (20, 20))

        width = height = 20
        px1, py1, px2, py2 = 5.0, 10.0, 15.0, 10.0
        max_d = math.sqrt(width**2 + height**2) * 0.45
        c1 = (255.0, 0.0, 0.0)
        c2 = (0.0, 255.0, 0.0)
        outer = (0.0, 0.0, 255.0)
        for x, y in ((5, 10), (15, 10), (0, 0), (10, 10)):
            d1 = math.hypot(x - px1, y - py1)
            d2 = math.hypot(x - px2, y - py2)
            op1 = max(0.0, 1.0 - d1 / max_d)
            op2 = max(0.0, 1.0 - d2 / max_d)
            total = op1 + op2
            if total > 1.0:
                op1, op2 = op1 / total, op2 / total
            op_out = max(0.0, 1.0 - (op1 + op2))
            expected = tuple(
                int(c1[i] * op1 + c2[i] * op2 + outer[i] * op_out) for i in range(3)
            ) + (255,)
            with self.subTest(pixel=(x, y)):
                self.assertEqual(img.getpixel((x, y)), expected)

        # The two glows are dominated by their own cores, while the far corner is outer blue.
        self.assertGreater(img.getpixel((5, 10))[0], 190)
        self.assertLess(img.getpixel((5, 10))[1], 70)
        self.assertGreater(img.getpixel((15, 10))[1], 190)
        self.assertLess(img.getpixel((15, 10))[0], 70)
        self.assertGreater(img.getpixel((0, 0))[2], 180)


class CardSaveTests(unittest.TestCase):
    def test_png_jpg_and_alpha_guard(self) -> None:
        logo = _logo((80, 40), color=(255, 255, 255, 255))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clear = render_card(logo, CardLook(aspect="square", bg_type="transparent"), 0.25)
            self.assertEqual(clear.size, (270, 270))
            png_path = save_card(clear, root / "nested" / "clear.png", "png")
            self.assertTrue(png_path.is_file())
            with Image.open(png_path) as reopened:
                self.assertEqual(reopened.format, "PNG")
                self.assertEqual(reopened.mode, "RGBA")
                self.assertEqual(reopened.getpixel((0, 0))[3], 0)

            jpg_path = root / "clear.jpg"
            with self.assertRaises(ValueError):
                save_card(clear, jpg_path, "jpg")
            self.assertFalse(jpg_path.exists())

            opaque = render_card(
                logo,
                CardLook(aspect="landscape", bg_type="linear", linear_from="#101010", linear_to="#707070"),
                0.25,
            )
            jpg_out = save_card(opaque, root / "opaque.jpg", "jpeg", jpeg_quality=80)
            self.assertEqual(jpg_out.suffix, ".jpg")
            with Image.open(jpg_out) as reopened:
                self.assertEqual(reopened.format, "JPEG")
                self.assertEqual(reopened.mode, "RGB")
                self.assertEqual(reopened.size, (480, 270))
            # PNG keeps the opaque alpha channel when the render is RGBA.
            png_out = save_card(opaque, root / "opaque.png", "png")
            with Image.open(png_out) as reopened:
                self.assertEqual(reopened.format, "PNG")
                self.assertEqual(reopened.mode, "RGBA")
                self.assertEqual(reopened.getpixel((0, 0))[3], 255)


if __name__ == "__main__":
    unittest.main()
