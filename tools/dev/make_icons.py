"""Генерация иконки Марка: синий круг с белой M."""


def main() -> None:
    import os
    from pathlib import Path

    from PIL import Image, ImageDraw, ImageFont

    from mark.paths import ROOT
    RES = ROOT / "android" / "MarkPhone" / "app" / "src" / "main" / "res"
    FONT = Path("C:/Windows/Fonts/arialbd.ttf")
    SIZES = {
        "mipmap-mdpi": 48,
        "mipmap-hdpi": 72,
        "mipmap-xhdpi": 96,
        "mipmap-xxhdpi": 144,
        "mipmap-xxxhdpi": 192,
    }

    for folder, size in SIZES.items():
        directory = RES / folder
        directory.mkdir(parents=True, exist_ok=True)
        scale = 4
        image = Image.new("RGBA", (size * scale, size * scale), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.ellipse((0, 0, size * scale - 1, size * scale - 1), fill=(30, 99, 168, 255))
        font = ImageFont.truetype(str(FONT), int(size * 2.2))
        box = draw.textbbox((0, 0), "M", font=font)
        width, height = box[2] - box[0], box[3] - box[1]
        draw.text(
            ((size * scale - width) / 2, (size * scale - height) / 2 - size * 0.2),
            "M",
            font=font,
            fill=(255, 255, 255, 255),
        )
        image.resize((size, size), Image.LANCZOS).save(directory / "ic_launcher.png")
        print(folder, size)


if __name__ == "__main__":
    main()
