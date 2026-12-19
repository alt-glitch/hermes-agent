"""What a picture's bytes say it is (magic bytes, never a name): one check for the vision tools and the
gateway's downloads (`main`'s `_looks_like_image` and `_sniff_mime_from_bytes`)."""


def sniff(data: bytes) -> str | None:
    """The image type its first bytes declare."""
    head = data[:64]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head.startswith(b"BM"):
        return "image/bmp"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        size = int.from_bytes(head[:4], "big")
        limit = 16 if size < 16 else min(size, len(head))
        brands = {head[8:12]} | {head[i:i + 4] for i in range(16, limit - 3, 4)}
        if brands & {b"avif", b"avis", b"av01"}:
            return "image/avif"
        if brands & {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"}:
            return "image/heic"
    return None


def extension(kind: str) -> str:
    """The extension a downloaded picture of type *kind* is named with (`main`'s Discord
    `_image_ext_from_content_type` and Slack `_IMAGE_CT_EXTS`): jpg, gif, webp, else png."""
    if "jpeg" in kind or "jpg" in kind:
        return "jpg"
    if "gif" in kind:
        return "gif"
    if "webp" in kind:
        return "webp"
    return "png"
