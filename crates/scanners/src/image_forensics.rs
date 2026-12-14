//! Cache small canonical RGB tiles. Compare only within a paper, with
//! separate evidence gates for strips, fluorescence, sparse dots and plates.
use crate::{Finding, Tier};
use anyhow::{Result, ensure};
use base64::{Engine, engine::general_purpose::STANDARD};
use image::{
    ImageReader, RgbImage,
    imageops::{self, FilterType},
};
use rayon::prelude::*;
use rustfft::{Fft, FftPlanner, num_complex::Complex32 as C};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    f32::consts::TAU,
    io::Cursor,
    sync::{Arc, LazyLock},
};

const N: usize = 40;
const ANGLES: usize = 128;
type BoxXYWH = [u32; 4];
#[derive(Debug, Serialize, Deserialize)]
pub struct Panel {
    pub xywh: BoxXYWH,
    pub rgb40: String,
}

fn segments(im: &RgbImage, r: BoxXYWH, out: &mut Vec<BoxXYWH>, depth: u8) {
    let [x, y, w, h] = r;
    if w < 32 || h < 32 {
        return;
    }
    // Cut along white gutters, preserving the dark background of IF plates.
    for vertical in [false, true] {
        let (n, m) = if vertical { (w, h) } else { (h, w) };
        let mut start = 0;
        let mut runs = vec![];
        for i in 0..=n {
            let blank = i == n
                || (0..m).all(|j| {
                    let (u, v) = if vertical { (i, j) } else { (j, i) };
                    im[(x + u, y + v)].0.iter().all(|&c| c >= 246)
                });
            if blank {
                if i - start >= 32 {
                    runs.push((start, i - start))
                }
                start = i + 1
            }
        }
        if depth < 5 && runs.len() >= 2 {
            for (k, len) in runs {
                let sub = if vertical {
                    [x + k, y, len, h]
                } else {
                    [x, y + k, w, len]
                };
                segments(im, sub, out, depth + 1)
            }
            return;
        }
    }
    out.push(r)
}
pub fn extract(data: &[u8]) -> Result<Vec<Panel>> {
    let mut reader = ImageReader::new(Cursor::new(data)).with_guessed_format()?;
    let mut limits = image::Limits::default();
    limits.max_alloc = Some(256 << 20);
    reader.limits(limits);
    let im = reader.decode()?.into_rgb8();
    Ok(describe(&im))
}
fn describe(im: &RgbImage) -> Vec<Panel> {
    let mut boxes = vec![];
    segments(im, [0, 0, im.width(), im.height()], &mut boxes, 0);
    boxes
        .into_par_iter()
        .filter_map(|xywh| {
            let [x, y, w, h] = xywh;
            let tile = imageops::resize(
                &imageops::crop_imm(im, x, y, w, h).to_image(),
                N as u32,
                N as u32,
                FilterType::Triangle,
            );
            let bytes = tile.as_raw();
            let (min, max) = bytes
                .iter()
                .fold((255u8, 0u8), |(l, h), &v| (l.min(v), h.max(v)));
            (max - min >= 15).then(|| Panel {
                xywh,
                rgb40: STANDARD.encode(bytes),
            })
        })
        .collect()
}
fn normalize(mut v: Vec<f32>) -> Vec<f32> {
    let mean = v.iter().sum::<f32>() / v.len() as f32;
    let norm = v
        .iter()
        .map(|x| (x - mean).powi(2))
        .sum::<f32>()
        .sqrt()
        .max(1e-6);
    v.iter_mut().for_each(|x| *x = (*x - mean) / norm);
    v
}
fn highpass(v: &[f32]) -> Vec<f32> {
    normalize(
        (0..N * N)
            .map(|i| {
                if !(N..N * (N - 1)).contains(&i) || i % N == 0 || i % N == N - 1 {
                    0.
                } else {
                    v[i] - (v[i - 1] + v[i + 1] + v[i + N] + v[i - N]) * 0.25
                }
            })
            .collect(),
    )
}
fn dot(a: &[f32], b: &[f32]) -> f32 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}
fn rank(v: &[f32]) -> Vec<f32> {
    let mut sorted = v.to_vec();
    sorted.sort_by(f32::total_cmp);
    v.iter()
        .map(|x| sorted.partition_point(|z| z < x) as f32 / (N * N) as f32)
        .collect()
}

static FFT: LazyLock<Arc<dyn Fft<f32>>> =
    LazyLock::new(|| FftPlanner::new().plan_fft_forward(ANGLES));
static INVERSE: LazyLock<Arc<dyn Fft<f32>>> =
    LazyLock::new(|| FftPlanner::new().plan_fft_inverse(ANGLES));
fn polar(v: &[f32]) -> Vec<C> {
    let mut f = vec![];
    for radius in 3..=18 {
        let mut ring: Vec<_> = (0..ANGLES)
            .map(|j| {
                let (sin, cos) = (TAU * j as f32 / ANGLES as f32).sin_cos();
                let (x, y) = (19.5 + radius as f32 * cos, 19.5 + radius as f32 * sin);
                let i = x as usize + N * y as usize;
                let (dx, dy) = (x.fract(), y.fract());
                (v[i] * (1. - dx) + v[i + 1] * dx) * (1. - dy)
                    + (v[i + N] * (1. - dx) + v[i + N + 1] * dx) * dy
            })
            .collect();
        let mean = ring.iter().sum::<f32>() / ANGLES as f32;
        ring.iter_mut().for_each(|x| *x -= mean);
        f.extend(ring)
    }
    let mut out: Vec<_> = normalize(f).into_iter().map(C::from).collect();
    FFT.process(&mut out);
    out
}
#[derive(Debug, Serialize)]
struct Score {
    zncc: f32,
    z: f32,
    margin: f32,
    degrees: f32,
    mirrored: bool,
}
fn rotation(a: &[C], b: &[C]) -> Score {
    let mut corr = vec![C::default(); 2 * ANGLES];
    for (j, (x, y)) in a.iter().zip(b).enumerate() {
        corr[j % ANGLES] += x.conj() * y;
        corr[ANGLES + j % ANGLES] += x * y
    }
    INVERSE.process(&mut corr);
    let scores: Vec<_> = corr.iter().map(|x| x.re / ANGLES as f32).collect();
    let (i, &zncc) = scores
        .iter()
        .enumerate()
        .max_by(|a, b| a.1.total_cmp(b.1))
        .unwrap();
    let null: Vec<_> = scores
        .iter()
        .enumerate()
        .filter(|(j, _)| {
            let delta = i.abs_diff(*j);
            i / ANGLES != j / ANGLES || (4..=ANGLES - 4).contains(&delta)
        })
        .map(|(_, x)| *x)
        .collect();
    let mean = null.iter().sum::<f32>() / null.len() as f32;
    let sd = (null.iter().map(|x| (x - mean).powi(2)).sum::<f32>() / null.len() as f32).sqrt();
    Score {
        zncc,
        z: (zncc - mean) / sd.max(1e-5),
        margin: zncc - null.into_iter().fold(-1., f32::max),
        degrees: (i % ANGLES) as f32 * 360. / ANGLES as f32,
        mirrored: i >= ANGLES,
    }
}
fn peripheral(gray: &[f32]) -> Option<Vec<f32>> {
    let mut peaks = vec![0.; N * N];
    let mut count = 0;
    for y in 2..N - 2 {
        for x in 2..N - 2 {
            let i = y * N + x;
            let neighbors = [gray[i - 1], gray[i + 1], gray[i - N], gray[i + N]];
            if neighbors.iter().all(|&v| v > gray[i] + 4.)
                && (x.abs_diff(N / 2).max(y.abs_diff(N / 2)) >= 8)
            {
                peaks[i] = 1.;
                count += 1
            }
        }
    }
    ((8..=130).contains(&count)).then(|| normalize(peaks))
}
struct Tile<'a> {
    asset: &'a str,
    r: BoxXYWH,
    channels: Vec<(usize, Vec<f32>)>,
    gray: Vec<f32>,
    polar: Vec<C>,
    peaks: Option<Vec<f32>>,
    strip: Option<(Vec<f32>, Vec<f32>)>,
}
impl<'a> Tile<'a> {
    fn new(asset: &'a str, p: &Panel) -> Result<Self> {
        let rgb = STANDARD.decode(&p.rgb40)?;
        ensure!(rgb.len() == 3 * N * N, "invalid RGB descriptor");
        let gray: Vec<_> = rgb
            .as_chunks::<3>()
            .0
            .iter()
            .map(|v| (v[0] as f32 + v[1] as f32 + v[2] as f32) / 3.)
            .collect();
        let color = rgb
            .as_chunks::<3>()
            .0
            .iter()
            .filter(|v| v.iter().max().unwrap() - v.iter().min().unwrap() > 20)
            .count()
            > N;
        let mut channels = vec![];
        if color && gray.iter().filter(|&&v| v < 30.).count() > N * N / 5 {
            for c in 0..3 {
                // Common white annotations and scale bars carry no channel information.
                let v: Vec<_> = rgb
                    .as_chunks::<3>()
                    .0
                    .iter()
                    .map(|v| (v[c] - v[0].min(v[1]).min(v[2])) as f32)
                    .collect();
                if v.iter().filter(|&&v| v > 30.).count() > 20
                    && v.iter().filter(|&&v| v < 25.).count() > N * N / 3
                {
                    channels.push((c, highpass(&v)))
                }
            }
        }
        let tissue = gray.iter().filter(|&&v| (12.0..241.).contains(&v)).count();
        let strip = if p.xywh[2] as f32 / p.xywh[3] as f32 > 2. && !color && tissue > N * N / 2 {
            let ranks = rank(&gray);
            let hp = highpass(&ranks);
            let flanks = normalize(
                hp.iter()
                    .enumerate()
                    .map(|(i, &v)| if (12..28).contains(&(i / N)) { 0. } else { v })
                    .collect(),
            );
            Some((normalize(ranks), flanks))
        } else {
            None
        };
        Ok(Self {
            asset,
            r: p.xywh,
            channels,
            gray: highpass(&gray),
            polar: if tissue > N * N / 3 {
                polar(&gray)
            } else {
                vec![]
            },
            peaks: peripheral(&gray),
            strip,
        })
    }
    fn compare(&self, b: &Tile) -> Option<Finding> {
        let hit = |rule, metrics| {
            Some(Finding::new(
                rule,
                Tier::Medium,
                json!({"assets":[self.asset,b.asset],"xywh":[self.r,b.r],"metrics":metrics}),
            ))
        };
        if let (Some((a, af)), Some((v, vf))) = (&self.strip, &b.strip) {
            for mode in ["identity", "180", "horizontal"] {
                let transform = |i: usize| match mode {
                    "180" => N * N - 1 - i,
                    "horizontal" => i / N * N + N - 1 - i % N,
                    _ => i,
                };
                let corr = |x: &[f32], y: &[f32]| {
                    x.iter()
                        .enumerate()
                        .map(|(i, t)| t * y[transform(i)])
                        .sum::<f32>()
                };
                let (bands, speckle) = (corr(a, v), corr(af, vf));
                if bands > 0.85 && speckle > 0.65 {
                    return hit(
                        "blot_speckle",
                        json!({"transform":mode,"rank":bands,"flanks":speckle}),
                    );
                }
            }
            return None;
        }
        if !self.channels.is_empty() && !b.channels.is_empty() {
            let same_row =
                self.asset == b.asset && self.r[1].abs_diff(b.r[1]) < self.r[3].min(b.r[3]) / 4;
            if same_row && self.channels.len() != b.channels.len() {
                return None;
            }
            for (i, a) in &self.channels {
                for (j, c) in &b.channels {
                    let score = dot(a, c);
                    if score > 0.9 {
                        return hit("fluorescence", json!({"channels":[i,j],"zncc":score}));
                    }
                }
            }
        }
        if let (Some(a), Some(c)) = (&self.peaks, &b.peaks) {
            let score = dot(a, c);
            if score > 0.85 {
                return hit("peripheral_peaks", json!({"zncc":score}));
            }
        }
        if self.polar.is_empty() || b.polar.is_empty() {
            return None;
        }
        let score = rotation(&self.polar, &b.polar);
        let hp = dot(&self.gray, &b.gray);
        let aligned = score.degrees == 0. && !score.mirrored;
        if score.z > 4. && score.margin > 0.10 && (hp > 0.93 || (!aligned && score.zncc > 0.88)) {
            return hit("panel_reuse", json!({"polar":score,"highpass":hp}));
        }
        None
    }
}
pub fn scan(figures: &[(&str, &[Panel])]) -> Result<Vec<Finding>> {
    let tiles: Vec<_> = figures
        .iter()
        .flat_map(|&(asset, panels)| panels.iter().map(move |p| Tile::new(asset, p)))
        .collect::<Result<_>>()?;
    Ok(tiles
        .par_iter()
        .enumerate()
        .flat_map_iter(|(i, t)| tiles[..i].iter().filter_map(move |prev| prev.compare(t)))
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::Rgb;
    fn texture(size: u32, angle: f32, mirror: bool) -> RgbImage {
        RgbImage::from_fn(size, size, |x, y| {
            let u = (x as f32 + 0.5) * 40. / size as f32 - 20.;
            let v = ((y as f32 + 0.5) * 40. / size as f32 - 20.) * if mirror { -1. } else { 1. };
            let (s, c) = angle.sin_cos();
            let (x, y) = (u * c - v * s, v * c + u * s);
            let t = 125.
                + 40. * (x * 0.72 + y * 0.2).cos()
                + 38. * (x * y * 0.12).sin()
                + 35. * (y * 1.1 + x * 0.53).sin();
            Rgb([t as u8; 3])
        })
    }
    fn compare(a: &RgbImage, b: &RgbImage) -> Vec<Finding> {
        scan(&[("a", &describe(a)), ("b", &describe(b))]).unwrap()
    }
    #[test]
    fn polar_zoom_mirror() {
        let base = texture(100, 0., false);
        for angle in [0., 0.73, 2.41, 5.68] {
            for mirror in [false, true] {
                assert!(
                    !compare(&base, &texture(170, angle, mirror)).is_empty(),
                    "{angle} {mirror}"
                )
            }
        }
    }
    fn noise(x: u32, y: u32, seed: u32) -> u8 {
        let n = (x + 287 * y + seed * 701).wrapping_mul(0x9e3779b9);
        ((n ^ (n >> 11)).wrapping_mul(0x48237127) >> 24) as u8
    }
    #[test]
    fn independent_panels() {
        let tile = |seed| RgbImage::from_fn(120, 120, |x, y| Rgb([noise(x, y, seed); 3]));
        assert!(compare(&tile(1), &tile(2)).is_empty())
    }
    #[test]
    fn blot_flanks() {
        let blot = |seed: u32, gamma: f32| {
            RgbImage::from_fn(160, 40, |x, y| {
                let t = if (16..24).contains(&y) && x % 30 < 19 {
                    55.
                } else {
                    165.
                };
                let v = (t + noise(x, y, seed) as f32 * 0.25) / 255.;
                Rgb([(255. * v.powf(gamma)) as u8; 3])
            })
        };
        let a = blot(1, 1.);
        for b in [
            blot(1, 1.6),
            imageops::flip_horizontal(&blot(1, 1.6)),
            imageops::rotate180(&blot(1, 1.6)),
        ] {
            assert_eq!(compare(&a, &b)[0].rule, "blot_speckle")
        }
        assert!(compare(&a, &blot(7, 1.)).is_empty())
    }
    #[test]
    fn split_merge() {
        let channel = |c: usize, merge: bool| {
            RgbImage::from_fn(40, 40, |x, y| {
                let mut v = [0; 3];
                v[c] = if noise(x, y, 3) > 170 { 180 } else { 0 };
                if merge {
                    v[2] = if noise(x, y, 1) > 170 { 180 } else { 0 }
                }
                Rgb(v)
            })
        };
        let a = channel(0, false);
        for c in [1, 2] {
            assert_eq!(compare(&a, &channel(c, false))[0].rule, "fluorescence")
        }
        let mut row = RgbImage::from_pixel(85, 40, Rgb([255; 3]));
        imageops::replace(&mut row, &a, 0, 0);
        imageops::replace(&mut row, &channel(0, true), 45, 0);
        let panels = describe(&row);
        assert_eq!(panels.len(), 2);
        assert!(scan(&[("row", &panels)]).unwrap().is_empty())
    }
    #[test]
    fn peripheral_constellation() {
        let make = |seed| {
            RgbImage::from_fn(40, 40, |x, y| {
                let edge = x.abs_diff(20).max(y.abs_diff(20)) >= 8;
                let dot = if edge {
                    noise(x, y, 1) > 242
                } else {
                    noise(x, y, seed) > 100
                };
                Rgb([if dot { 0 } else { 235 }; 3])
            })
        };
        assert_eq!(compare(&make(9), &make(6))[0].rule, "peripheral_peaks")
    }
}
