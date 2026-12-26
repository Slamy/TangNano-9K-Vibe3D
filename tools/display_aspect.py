"""Host-side projection for 4:3 output or an anamorphic 16:9 view."""


def horizontal_factor(aspect):
    if aspect == "4:3":
        return 1.0
    if aspect == "16:9":
        return 640 / 854
    raise ValueError("aspect must be 4:3 or 16:9")


def preview_width(aspect):
    horizontal_factor(aspect)
    return 854 if aspect == "16:9" else 640


def add_aspect_argument(parser):
    parser.add_argument(
        "--aspect",
        choices=("4:3", "16:9"),
        default="4:3",
        help="16:9 squeezes into 640x480; set the monitor to stretch to 16:9",
    )
