//! Pictures for a message. Core decodes and shrinks them here, off the interface thread, and
//! saves only the pixels: camera location and other hidden details never leave the original file.
use std::{io::Cursor, path::Path};

use iced::widget::image::Handle;
use image::{DynamicImage, ImageDecoder, ImageFormat, ImageReader, codecs::jpeg::JpegEncoder};

/// Enough detail for small text in a screenshot. The vision reader works at about this size.
const SIDE: u32 = 2048;
const THUMB: u32 = 680;
const TILE: u32 = 264;
const FILE_LIMIT: u64 = 60_000_000;
/// A photograph reads as well at this size, in about half the time.
const PHOTO_SIDE: u32 = 1280;
pub const MAX: usize = 8;

/// A picture that is ready to send, with a small copy to show.
#[derive(Debug, Clone)]
pub struct Picture {
    pub name: String,
    pub bytes: Vec<u8>,
    pub thumb: Thumb,
}

/// Small copies for the interface. The corners are part of the pixels, because the software
/// renderer neither rounds nor crops an image.
#[derive(Debug, Clone)]
pub struct Thumb {
    /// A square cut from the middle.
    pub tile: Handle,
    /// The whole picture, and the size to show it at.
    pub whole: Handle,
    pub width: f32,
    pub height: f32,
}

impl Thumb {
    #[cfg(test)]
    pub fn sample(width: u32, height: u32, blue: u8) -> Self {
        let paint = |x, y| image::Rgb([(x * 255 / width) as u8, (y * 255 / height) as u8, blue]);
        Self::new(&image::RgbImage::from_fn(width, height, paint).into())
    }

    fn new(picture: &DynamicImage) -> Self {
        let small = shrink(picture, THUMB);
        let (width, height) = (small.width() as f32, small.height() as f32);
        let scale = (340. / width).min(300. / height).min(1.);
        let side = small.width().min(small.height());
        let tile = small
            .crop_imm(
                (small.width() - side) / 2,
                (small.height() - side) / 2,
                side,
                side,
            )
            .resize_exact(TILE, TILE, image::imageops::FilterType::Triangle);
        Self {
            tile: rounded(&tile, TILE as f32 * 0.17),
            whole: rounded(&small, 16. / scale),
            width: width * scale,
            height: height * scale,
        }
    }
}

fn shrink(picture: &DynamicImage, side: u32) -> DynamicImage {
    if picture.width().max(picture.height()) > side {
        picture.resize(side, side, image::imageops::FilterType::Triangle)
    } else {
        picture.clone()
    }
}

fn rounded(picture: &DynamicImage, radius: f32) -> Handle {
    let mut pixels = picture.to_rgba8();
    let (width, height) = (pixels.width() as f32, pixels.height() as f32);
    let radius = radius.min(width / 2.).min(height / 2.);
    for (x, y, pixel) in pixels.enumerate_pixels_mut() {
        let (x, y) = (x as f32 + 0.5, y as f32 + 0.5);
        let across = (radius - x).max(x - (width - radius)).max(0.);
        let down = (radius - y).max(y - (height - radius)).max(0.);
        let edge = (radius + 0.5 - across.hypot(down)).clamp(0., 1.);
        pixel[3] = (f32::from(pixel[3]) * edge) as u8;
    }
    Handle::from_rgba(pixels.width(), pixels.height(), pixels.into_raw())
}

pub fn supported(path: &Path) -> bool {
    path.extension()
        .and_then(|ext| ext.to_str())
        .is_some_and(|ext| {
            ["png", "jpg", "jpeg", "webp", "gif", "bmp"]
                .iter()
                .any(|known| ext.eq_ignore_ascii_case(known))
        })
}

pub fn open(path: &Path) -> Result<Picture, String> {
    if path.to_string_lossy().starts_with(r"\\") {
        return Err("Copy the image to this computer first.".into());
    }
    let meta = path
        .symlink_metadata()
        .map_err(|_| "Core could not open this image.")?;
    if !meta.is_file() || meta.len() > FILE_LIMIT {
        return Err("Choose an image file up to 60 MB.".into());
    }
    let bytes = std::fs::read(path).map_err(|_| "Core could not open this image.")?;
    let name = path
        .file_name()
        .map_or("Image".into(), |name| name.to_string_lossy().into_owned());
    prepare(decode(&bytes)?, name)
}

fn decode(bytes: &[u8]) -> Result<DynamicImage, String> {
    let read = || -> image::ImageResult<DynamicImage> {
        let mut decoder = ImageReader::new(Cursor::new(bytes))
            .with_guessed_format()?
            .into_decoder()?;
        let turn = decoder.orientation()?;
        let mut picture = DynamicImage::from_decoder(decoder)?;
        picture.apply_orientation(turn);
        Ok(picture)
    };
    read().map_err(|_| "Core could not read this image. Use PNG, JPEG, WebP, GIF or BMP.".into())
}

fn prepare(mut picture: DynamicImage, name: String) -> Result<Picture, String> {
    if picture.width().max(picture.height()) > SIDE {
        picture = picture.resize(SIDE, SIDE, image::imageops::FilterType::CatmullRom);
    }
    // Models see transparency as black. White matches what people see in most apps.
    let mut flat = picture.to_rgba8();
    for pixel in flat.pixels_mut() {
        let alpha = u32::from(pixel[3]);
        for channel in &mut pixel.0[..3] {
            *channel = ((u32::from(*channel) * alpha + 255 * (255 - alpha)) / 255) as u8;
        }
        pixel[3] = 255;
    }
    let flat = DynamicImage::ImageRgba8(flat);
    let rgb = flat.to_rgb8();
    let failed = |_| "Core could not prepare this image.".to_owned();
    let mut bytes = Vec::new();
    rgb.write_to(&mut Cursor::new(&mut bytes), ImageFormat::Png)
        .map_err(failed)?;
    // Screenshots, text and drawings compress well. A picture that does not is a photograph.
    if bytes.len() > (rgb.width() * rgb.height() / 2) as usize {
        bytes.clear();
        let photo = shrink(&flat, PHOTO_SIDE).to_rgb8();
        JpegEncoder::new_with_quality(&mut bytes, 90)
            .encode_image(&photo)
            .map_err(failed)?;
    }
    Ok(Picture {
        name,
        bytes,
        thumb: Thumb::new(&flat),
    })
}

/// Small copies of a saved picture, for the chat.
pub fn thumb(bytes: &[u8]) -> Option<Thumb> {
    decode(bytes).ok().map(|picture| Thumb::new(&picture))
}

/// A saved picture at full size, for the viewer.
pub fn whole(bytes: &[u8]) -> Option<Handle> {
    let picture = decode(bytes).ok()?;
    let pixels = picture.to_rgba8();
    Some(Handle::from_rgba(
        pixels.width(),
        pixels.height(),
        pixels.into_raw(),
    ))
}

/// Pictures on the clipboard: a screenshot, a copied image or copied image files.
/// Text wins, because apps such as Word put a picture beside the text they copy.
#[cfg(windows)]
pub fn paste() -> Result<Vec<Picture>, String> {
    use clipboard_win::{Clipboard, formats, raw};
    let (files, bitmap) = {
        let _open = Clipboard::new_attempts(8).map_err(|_| "The clipboard is busy.")?;
        if raw::is_format_avail(formats::CF_UNICODETEXT) {
            return Ok(Vec::new());
        }
        let mut files = Vec::new();
        let mut bitmap = Vec::new();
        if raw::is_format_avail(formats::CF_HDROP) {
            let _ = raw::get_file_list_path(&mut files);
        } else if raw::is_format_avail(formats::CF_BITMAP) {
            let _ = raw::get_bitmap(&mut bitmap);
        }
        (files, bitmap)
    };
    if !bitmap.is_empty() {
        return Ok(vec![prepare(decode(&bitmap)?, "Pasted image".into())?]);
    }
    files
        .iter()
        .filter(|path| supported(path))
        .take(MAX)
        .map(|path| open(path))
        .collect()
}

#[cfg(not(windows))]
pub fn paste() -> Result<Vec<Picture>, String> {
    Ok(Vec::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pictures_shrink_flatten_and_keep_their_shape() {
        let clear = DynamicImage::new_rgba8(4096, 1024);
        let ready = prepare(clear, "wide.png".into()).unwrap();
        let back = decode(&ready.bytes).unwrap();
        assert_eq!((back.width(), back.height()), (2048, 512));
        assert_eq!(back.to_rgb8().get_pixel(5, 5).0, [255, 255, 255]);
        assert_eq!((ready.thumb.width, ready.thumb.height), (340., 85.));
        let Handle::Rgba {
            width,
            height,
            pixels,
            ..
        } = ready.thumb.tile
        else {
            panic!("thumbnail")
        };
        assert_eq!((width, height), (264, 264));
        // Round corners, solid middle.
        assert!(pixels[3] == 0 && pixels[(132 * 264 + 132) * 4 + 3] == 255);
        assert!(whole(&ready.bytes).is_some() && thumb(b"no").is_none());
    }

    #[test]
    fn noisy_photos_stay_well_under_the_upload_limit() {
        let mut seed = 7u32;
        let noise = image::RgbImage::from_fn(2048, 1536, |_, _| {
            seed = seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            image::Rgb([(seed >> 24) as u8, (seed >> 16) as u8, (seed >> 8) as u8])
        });
        let ready = prepare(noise.into(), "photo".into()).unwrap();
        assert!(ready.bytes.starts_with(&[0xFF, 0xD8]) && ready.bytes.len() < 12_000_000);
        assert_eq!(decode(&ready.bytes).unwrap().width(), 1280);
    }

    #[test]
    fn only_local_image_files_open() {
        assert!(supported(Path::new("a.PNG")) && !supported(Path::new("a.txt")));
        assert!(open(Path::new(r"\\server\share\a.png")).is_err());
        assert!(open(Path::new("missing.png")).is_err());
        assert!(decode(b"not a picture").is_err());
    }
}
