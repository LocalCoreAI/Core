"""Pictures attached to messages. The desktop app decodes and shrinks each one before it arrives here."""
import base64
import struct
from uuid import UUID, uuid4

from fastapi import Request, Response

from .contracts import AppError, ImageRef

LIMIT = 12_000_000
READER_TOKENS = 1536


def IMAGE_TOKENS(image: ImageRef) -> int:
    """Qwen uses one token for each 32 x 32 block, up to the reader's limit, plus its markers."""
    return min(READER_TOKENS, (image.width // 32 + 1) * (image.height // 32 + 1)) + 8


def inspect(data: bytes) -> tuple[str, int, int]:
    """Read the size from the header. Only the two formats the desktop app writes are accepted."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        return "image/png", width, height
    if data[:3] == b"\xff\xd8\xff":
        at = 2
        while at + 9 < len(data) and data[at] == 0xFF:
            kind, length = data[at + 1], int.from_bytes(data[at + 2:at + 4], "big")
            if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[at + 5:at + 9])
                return "image/jpeg", width, height
            if length < 2:
                break
            at += 2 + length
    raise AppError("This image could not be read. Use a PNG, JPEG, WebP, GIF or BMP file.", 422)


def load(store, ids) -> dict[str, str]:
    """Data URLs for the engine, by image ID."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return {}
    with store.connection() as db:
        rows = db.execute(f"SELECT id, mime, data FROM images WHERE id IN ({','.join('?' * len(wanted))})", wanted).fetchall()
    return {row["id"]: f"data:{row['mime']};base64,{base64.b64encode(row['data']).decode()}" for row in rows}


def references(store, ids) -> tuple[ImageRef, ...]:
    with store.connection() as db:
        found = {row["id"]: ImageRef(**dict(row)) for row in db.execute(
            f"SELECT id, name, width, height FROM images WHERE id IN ({','.join('?' * len(ids))})", [str(i) for i in ids])}
    if any(str(i) not in found for i in ids):
        raise AppError("An attached image is no longer available. Attach it again.", 422)
    return tuple(found[str(i)] for i in ids)


def save(store, image: ImageRef, data: bytes, mime="image/png"):
    with store.connection() as db:
        db.execute("INSERT INTO images VALUES (?,?,?,?,?,?,datetime('now'))", (image.id, image.name, mime, image.width, image.height, data))


def sweep(db):
    """Remove pictures no message uses. A day of grace covers drafts that are not sent yet."""
    db.execute("""DELETE FROM images WHERE created < datetime('now','-1 day') AND id NOT IN (
        SELECT json_extract(value,'$.id') FROM messages, json_each(messages.document,'$.images'))""")


def routes(app, store):
    @app.post("/api/images", status_code=201)
    async def add(request: Request, name: str = "Image") -> ImageRef:
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > LIMIT:
                raise AppError("This image is too large.", 413)
        mime, width, height = inspect(bytes(data))
        image = ImageRef(id=str(uuid4()), name=name[:200] or "Image", width=width, height=height)
        with store.connection() as db:
            db.execute("INSERT INTO images VALUES (?,?,?,?,?,?,datetime('now'))",
                       (image.id, image.name, mime, width, height, bytes(data)))
        return image

    @app.get("/api/images/{image}")
    async def show(image: UUID) -> Response:
        with store.connection() as db:
            row = db.execute("SELECT mime, data FROM images WHERE id=?", (str(image),)).fetchone()
        if row is None:
            raise AppError("Image not found.", 404)
        return Response(row["data"], media_type=row["mime"])
