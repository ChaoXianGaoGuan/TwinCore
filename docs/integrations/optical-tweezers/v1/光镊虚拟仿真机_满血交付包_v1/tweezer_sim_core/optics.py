"""Full-blooded 3-stage 830 nm coherent relay + 780 nm sCMOS fluorescence + Ramsey physics.

Supports:
  - Default Post-Chamber CCD ("post") and optional Pre-Chamber CCD ("pre")
  - All 8 global Zernike modes at upstream, main objective, and rear objective
  - Space-varying field curvature, off-axis radial coma, vignetting, outer annulus
  - Rear NA clipping, 4f symmetric / 180° / arbitrary rotation mounting, pupil scaling
  - Camera defocus/shift, beam shift, SLM LUT nonlinearity, atom source loss
  - 780 nm reciprocal fluorescence sCMOS synthesis & finite-shot Ramsey readout
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property, lru_cache
from types import MappingProxyType

import numpy as np
from numpy.typing import NDArray
from scipy.fft import fft2, fftshift, ifft2, ifftshift
from scipy.special import expit

from .hologram import FocalGrid, Hologram, forward_unshifted_subgrid, zernike_basis
from .protocol import OpticalParams, PathState, ZERNIKE_MODES

WAVELENGTH_UM = 0.830
FLUO_WAVELENGTH_UM = 0.780
PIXEL_UM = 5.4 / 24.0
PRIMARY_NA = WAVELENGTH_UM / (2.0 * 4.0 * PIXEL_UM)


def _readonly(values: np.ndarray) -> np.ndarray:
    values.setflags(write=False)
    return values


@dataclass(frozen=True)
class Profile:
    name: str
    side: int
    pupil_diameter_px: int
    fft_size: int
    site_spacing_px: int
    ccd_side: int
    pixel_um: float = PIXEL_UM

    @property
    def n_sites(self) -> int:
        return self.side**2

    @property
    def grid_shape(self) -> tuple[int, int]:
        return self.side, self.side

    @property
    def ccd_shape(self) -> tuple[int, int]:
        return self.ccd_side, self.ccd_side

    @property
    def field_width_um(self) -> float:
        return self.pupil_diameter_px * WAVELENGTH_UM / (2.0 * PRIMARY_NA)

    @property
    def site_pitch_um(self) -> float:
        return self.site_spacing_px * self.field_width_um / self.fft_size

    @property
    def corner_um(self) -> float:
        return float(self.site_pitch_um * (self.side - 1) / np.sqrt(2.0))

    @cached_property
    def target_xy_um(self) -> np.ndarray:
        axis = (np.arange(self.side) - (self.side - 1) / 2.0) * self.site_pitch_um
        x, y = np.meshgrid(axis, -axis)
        return _readonly(np.column_stack((x.ravel(), y.ravel())))

    @cached_property
    def site_centers_px(self) -> np.ndarray:
        centers = self.ccd_side // 2 + self.target_xy_um * (1.0, -1.0) / self.pixel_um
        return _readonly(centers.astype(np.float32))

    @cached_property
    def site_coords_norm(self) -> np.ndarray:
        return _readonly((self.target_xy_um / (self.pixel_um * self.ccd_side / 2.0)).astype(np.float32))

    def synthesis_grid(self) -> FocalGrid:
        return FocalGrid(
            self.grid_shape, self.pupil_diameter_px, self.fft_size,
            self.site_spacing_px, (self.fft_size, self.fft_size),
        )


PROFILES = MappingProxyType({
    "compact_64": Profile("compact_64", 8, 128, 512, 24, 256),
    "wide_64": Profile("wide_64", 8, 128, 896, 114, 512),
    "wide_400": Profile("wide_400", 20, 256, 1024, 24, 512),
})


def get_profile(name: str) -> Profile:
    if name not in PROFILES:
        raise ValueError(f"Unknown array profile {name!r}. Choose from {tuple(PROFILES)}")
    return PROFILES[name]


def _phasor(phase: np.ndarray) -> np.ndarray:
    return np.exp(1j * phase).astype(np.complex64)


def _forward(field: np.ndarray) -> np.ndarray:
    return fftshift(fft2(ifftshift(field), norm="ortho", overwrite_x=True, workers=1))


# -------- Ramsey forward law (calibrated to neutral-atom magic trap) --------
_RAMSEY_WAIT_S = 0.040
_DLS_CURVATURE_HZ = 15.0
_MAGIC_COHERENCE_S = 0.30
_DEPTH_SLOPE_RATE_PER_S = 21.0
_ABERRATION_RATE_PER_S = 13.0
_LOADING_DEPTH = 0.36
_LOADING_WIDTH = 0.08
_SPAM_ERROR = 0.02


def ideal_ramsey_probabilities(
    relative_depth: NDArray[np.float64],
    strehl: NDArray[np.float64],
    *,
    atom_source_scale: float = 1.0,
) -> NDArray[np.float64]:
    """Noiseless ensemble-averaged Ramsey success probabilities per site."""
    depth_error = relative_depth - 1.0
    freq_shift_hz = _DLS_CURVATURE_HZ * np.square(depth_error)
    phase = 2.0 * np.pi * _RAMSEY_WAIT_S * freq_shift_hz
    inv_t2 = (
        1.0 / _MAGIC_COHERENCE_S
        + _DEPTH_SLOPE_RATE_PER_S * np.abs(depth_error)
        + _ABERRATION_RATE_PER_S * (1.0 - strehl)
    )
    coherence = np.exp(-np.square(_RAMSEY_WAIT_S * inv_t2))
    loading = atom_source_scale * expit((relative_depth - _LOADING_DEPTH) / _LOADING_WIDTH)
    return loading * 0.5 * (1.0 + coherence * np.cos(phase))


def sample_ramsey_scores(
    probabilities: NDArray[np.float64],
    n_shots: int,
    rng: np.random.Generator,
) -> NDArray[np.float32]:
    observed = _SPAM_ERROR + (1.0 - 2.0 * _SPAM_ERROR) * probabilities
    return (rng.binomial(n_shots, observed) / n_shots).astype(np.float32)


# -------- 780 nm Return Fluorescence sCMOS Synthesizer --------
class ReturnFluorescenceModel:
    """Reciprocal 780 nm scalar fluorescence PSF + single-atom loading & photon noise."""

    def __init__(self, diameter: int = 64, patch_size: int = 16, pixel_pitch_um: float = 0.30):
        self.d = diameter
        self.width = patch_size
        self.pixel_pitch_um = pixel_pitch_um
        self.k = 2.0 * np.pi / FLUO_WAVELENGTH_UM
        self.ratio = WAVELENGTH_UM / FLUO_WAVELENGTH_UM
        axis = (np.arange(diameter) + 0.5) * (2.0 / diameter) - 1.0
        self.x, self.y = np.meshgrid(axis, -axis)
        radius = np.hypot(self.x, self.y)
        self.stop = radius <= 1.0
        self.basis = zernike_basis(radius, np.arctan2(self.y, self.x), self.stop)
        self.kz = self.k * (np.sqrt(1.0 - (PRIMARY_NA * radius) ** 2) - 1.0)
        self.annulus = np.sin(np.pi * np.clip((radius - 0.75) / 0.25, 0.0, 1.0)) ** 2 * self.stop
        coords = (np.arange(2 * self.width) - self.width - 0.5) * (pixel_pitch_um / 2.0)
        self.dft = np.exp(1j * self.k * PRIMARY_NA * np.outer(coords, axis)).astype(np.complex64)
        self.norm = (PRIMARY_NA * pixel_pitch_um / (diameter * FLUO_WAVELENGTH_UM)) ** 2
        self.norm /= self.stop.sum()

    def psf_per_site(
        self,
        profile: Profile,
        state: PathState,
        xyz: np.ndarray,
        defocus_probe_rad: float = 0.0,
    ) -> np.ndarray:
        delta = xyz[:, :2] - profile.target_xy_um
        sx, sy = np.clip(xyz[:, :2] / profile.corner_um, -1.0 / np.sqrt(2.0), 1.0 / np.sqrt(2.0)).T
        radius2 = np.minimum(sx * sx + sy * sy, 1.0)
        base = np.einsum("k,kij->ij", state.main_z, self.basis) + state.outer_rad * self.annulus
        if defocus_probe_rad:
            base = base + (defocus_probe_rad / self.ratio) * self.basis[0]
        modes = np.stack((self.x, self.y, self.kz, self.basis[0], self.basis[4], self.basis[3]))
        coeff = np.column_stack((
            -self.k * PRIMARY_NA * delta,
            xyz[:, 2],
            self.ratio * state.main_curvature_rad * radius2,
            self.ratio * state.main_field_coma_rad * sx,
            self.ratio * state.main_field_coma_rad * sy,
        ))
        result = np.empty((profile.n_sites, self.width, self.width), dtype=np.float64)
        for first in range(0, profile.n_sites, 64):
            sl = slice(first, first + 64)
            phase = (coeff[sl] @ modes.reshape(len(modes), -1)).reshape(-1, self.d, self.d)
            phase += self.ratio * base
            pupil = np.exp(1j * phase).astype(np.complex64) * self.stop
            intensity = np.abs(self.dft @ pupil @ self.dft.T) ** 2
            samples = intensity.reshape(-1, self.width, 2, self.width, 2)
            result[sl] = samples.sum(axis=(2, 4), dtype=np.float64) * self.norm
        return result * (1.0 - state.main_vignetting * radius2)[:, None, None]

    def sample_batch(
        self,
        prop: "Propagation",
        n_shots: int,
        rng: np.random.Generator,
        *,
        defocus_probe_rad: float = 0.0,
        photons_per_atom: float = 70.0,
        bg_photons_per_px: float = 1.2,
        read_noise_e: float = 1.6,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Synthesize noisy (n_shots, n_sites, P, P) fluorescence patches, ROI counts & loading."""
        p = prop.model.profile
        state = prop.state
        psfs = self.psf_per_site(p, state, prop.centers_um, defocus_probe_rad=defocus_probe_rad)
        # Schymik-inspired loading curve & AC-Stark photon yield
        capture_depth = prop.well_depths * np.sqrt(np.clip(prop.strehl, 0.0, 1.0))
        load_prob = 0.55 * state.atom_source_scale * expit((capture_depth - 0.36) / 0.08)
        pos_depth = np.maximum(prop.well_depths, 0.0)
        mean_photons = photons_per_atom * np.exp(-0.62 * (pos_depth**1.35 - 1.0))

        loaded = rng.random((n_shots, p.n_sites)) < load_prob[None, :]
        expected_sig = (
            loaded[:, :, None, None]
            * mean_photons[None, :, None, None]
            * psfs[None, :, :, :]
        )
        lam = np.maximum(expected_sig + bg_photons_per_px, 0.0)
        noisy = rng.poisson(lam).astype(np.float32) + rng.normal(
            0.0, read_noise_e, size=lam.shape
        ).astype(np.float32)
        bg_total = float(bg_photons_per_px * self.width * self.width)
        site_counts = noisy.sum(axis=(2, 3), dtype=np.float32) - bg_total
        loading_rate = loaded.mean(axis=0).astype(np.float32)
        return noisy, site_counts, loading_rate


# -------- Core 3-Stage Coherent Post-Chamber Optics --------
class PostChamberOptics:
    """830 nm coherent 3-stage optical relay supporting both post-CCD and pre-CCD."""

    def __init__(self, profile: str | Profile = "wide_64", seed: int = 42):
        self.profile = p = get_profile(profile) if isinstance(profile, str) else profile
        self.seed = int(seed)
        rng = np.random.default_rng(np.random.SeedSequence(seed).spawn(1)[0])
        self.hologram = Hologram(p.synthesis_grid(), rng, fft_precision="float32")
        self.d = d = p.pupil_diameter_px
        self.axis = axis = np.arange(d) - d / 2.0 + 0.5
        self.x, self.y = np.meshgrid(2.0 * axis / d, -2.0 * axis / d)
        self.rho = np.hypot(self.x, self.y)
        self.aperture = self.rho <= 1.0
        self.basis = self.hologram.zernike_basis
        band = np.clip((self.rho - 0.75) / 0.25, 0.0, 1.0)
        self.annulus = np.sin(np.pi * band) ** 2 * self.aperture
        self.kz = (2.0 * np.pi / WAVELENGTH_UM) * (np.sqrt(1.0 - (PRIMARY_NA * self.rho) ** 2) - 1.0)
        phase = -np.pi * (np.arange(d) - d // 2) / d
        self._half_step = _phasor(phase[:, None] + phase)

        extent = p.corner_um / np.sqrt(2.0)
        xy = np.clip(np.fft.fftfreq(d) * p.field_width_um, -extent, extent) / p.corner_um
        self.field_x, self.field_y = np.meshgrid(xy, -xy)
        self.field_r2 = np.minimum(1.0, self.field_x**2 + self.field_y**2)

        reference = self.hologram.pupil_field(np.ones(p.n_sites), np.zeros(len(ZERNIKE_MODES)))
        raw_peaks, self._reference_fraction = self._spot_samples(reference)
        self.magic_peak = float(raw_peaks.mean())
        self._camera_gain = 1750.0 / self.magic_peak
        self.fluorescence = ReturnFluorescenceModel()

    def propagate(
        self,
        params: OpticalParams,
        state: PathState = PathState(),
        *,
        extra_defocus_probe_rad: float = 0.0,
    ) -> "Propagation":
        weights = np.asarray(params.weights, dtype=np.float64)
        coeffs = np.asarray(params.zernike_coeffs, dtype=np.float64).copy()
        if extra_defocus_probe_rad:
            coeffs[0] += float(extra_defocus_probe_rad)
        if weights.shape != (self.profile.n_sites,) or not np.all(weights > 0):
            raise ValueError("weights must be positive array of shape (n_sites,)")
        if coeffs.shape != (len(ZERNIKE_MODES),):
            raise ValueError("zernike_coeffs must have length 8")

        tilt_phase = None
        dx, dy = params.lateral_shift_um
        if dx != 0.0 or dy != 0.0:
            tilt_phase = (-2.0 * np.pi * PRIMARY_NA / WAVELENGTH_UM) * (
                self.x * float(dx) + self.y * float(dy)
            )

        pupil = self.hologram.pupil_field(
            weights,
            coeffs,
            front_zernike_drift=state.upstream_z,
            beam_shift_norm=state.beam_shift_norm,
            slm_lut_nonlinearity=state.slm_lut_nonlinearity,
            tilt_phase=tilt_phase,
            phase_map_uint8=params.phase_map_uint8,
        )
        # Apply optional SLM field curvature compensation before main objective
        if params.field_curvature_rad:
            pupil = self._field_operator(
                pupil, self.basis, self.aperture,
                float(params.field_curvature_rad), 0.0, 0.0, rear=False,
            )
        pupil = pupil * np.sqrt(float(params.power_scale) * float(state.upstream_power))
        return Propagation(self, state, pupil, float(params.power_scale), float(params.lcvr_offset))

    def slm_phase_uint8(
        self, params: OpticalParams, *, extra_defocus_probe_rad: float = 0.0
    ) -> NDArray[np.uint8]:
        """Export the exact 8-bit grayscale SLM phase map (0..255) for hardware or display."""
        coeffs = np.asarray(params.zernike_coeffs, dtype=np.float64).copy()
        if extra_defocus_probe_rad:
            coeffs[0] += float(extra_defocus_probe_rad)
        dx, dy = params.lateral_shift_um
        tilt_phase = None
        if dx != 0.0 or dy != 0.0:
            tilt_phase = (-2.0 * np.pi * PRIMARY_NA / WAVELENGTH_UM) * (
                self.x * float(dx) + self.y * float(dy)
            )
        return self.hologram.slm_phase_uint8(
            np.asarray(params.weights, dtype=np.float64),
            coeffs,
            tilt_phase=tilt_phase,
            phase_map_uint8=params.phase_map_uint8,
        )

    @lru_cache(maxsize=8)
    def _oriented_basis(self, angle_deg: float, scale: float) -> np.ndarray:
        if angle_deg == 0.0 and scale == 1.0:
            return self.basis
        theta = np.arctan2(self.y, self.x) - np.deg2rad(angle_deg)
        return zernike_basis(self.rho * scale, theta, self.aperture)

    def _field_operator(
        self,
        pupil: np.ndarray,
        basis: np.ndarray,
        aperture: np.ndarray,
        curvature: float,
        coma: float,
        loss: float,
        *,
        rear: bool,
        angle_deg: float = 0.0,
    ) -> np.ndarray:
        """Energy-conserving Hermitian space-varying field curvature, radial coma & vignetting."""
        if loss:
            field = fft2(pupil, norm="ortho", workers=1)
            field *= np.sqrt(np.maximum(0.0, 1.0 - loss * self.field_r2))
            pupil = ifft2(field, norm="ortho", overwrite_x=True, workers=1) * aperture
        if not curvature and not coma:
            return pupil
        pupil_terms, field_terms = [], []
        if curvature:
            pupil_terms.append(basis[0])
            field_terms.append(curvature * self.field_r2)
        if coma:
            x, y = self.field_x, self.field_y
            if rear:
                x, y = -x, -y
            c, s = np.cos(np.deg2rad(angle_deg)), np.sin(np.deg2rad(angle_deg))
            field_terms.extend((coma * (c * x + s * y), coma * (c * y - s * x)))
            pupil_terms.extend((basis[4], basis[3]))
        z = np.asarray(pupil_terms, dtype=np.float32)
        b = np.asarray(field_terms, dtype=np.float32)
        bound = float(np.sum(np.max(np.abs(z), axis=(1, 2)) * np.max(np.abs(b), axis=(1, 2))))
        steps = max(1, int(np.ceil(bound / 2.0)))
        order, error = 0, bound / steps
        while error > 1e-6 / steps:
            order += 1
            error *= bound / (steps * (order + 1))
        batch = np.empty((len(z) + 1, self.d, self.d), dtype=np.complex64)
        for _ in range(steps):
            term = pupil
            summed = pupil.copy()
            for k in range(1, order + 1):
                batch[0] = term
                np.multiply(z, term, out=batch[1:])
                focal = fft2(batch, norm="ortho", overwrite_x=True, workers=1)
                combined = np.einsum("kij,kij->ij", b, focal[1:])
                np.multiply(b, focal[0], out=focal[1:])
                focal[0] = combined
                angular = ifft2(focal, norm="ortho", overwrite_x=True, workers=1)
                term = angular[0] + np.einsum("kij,kij->ij", z, angular[1:])
                term *= aperture
                term *= 0.5j / (k * steps)
                summed += term
            pupil = summed
        return pupil

    @lru_cache(maxsize=6)
    def _sampling(self, radius: int, step_um: float) -> np.ndarray:
        centers = self.profile.target_xy_um[: self.profile.side, 0]
        offsets = step_um * np.arange(-radius, radius + 1)
        coords = (centers[:, None] + offsets).ravel()
        return _phasor((-2.0 * np.pi / self.profile.field_width_um) * coords[:, None] * self.axis)

    def _patches(self, pupil: np.ndarray, radius: int, step_um: float) -> np.ndarray:
        matrix = self._sampling(radius, step_um)
        field = (matrix @ pupil @ matrix.T) / self.d
        n, width = self.profile.side, 2 * radius + 1
        return (
            (np.abs(field) ** 2)
            .reshape(n, width, n, width)
            .transpose(0, 2, 1, 3)
            .reshape(n * n, width, width)
        )

    def _spot_samples(self, pupil: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        radius = 4
        patches = self._patches(pupil, radius, 2.0 * self.profile.pixel_um)
        dy, dx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
        energy = patches[:, dx * dx + dy * dy <= radius**2].sum(axis=1, dtype=np.float64)
        peaks = patches[:, radius, radius].astype(float)
        return peaks, np.divide(peaks, energy, out=np.zeros_like(peaks), where=energy > 0)

    @lru_cache(maxsize=17)
    def _axial_phase(self, z_um: float) -> np.ndarray:
        return _phasor(z_um * self.kz)

    def _wells(
        self, pupil: np.ndarray, *, extended: bool = False
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        radius = 4 if extended else 2
        dx, dz = (2 if extended else 1) * self.profile.pixel_um, 2.0
        zs = np.arange(-6, 7) * dz if extended else np.arange(-4, 5) * dz
        cube = np.stack([self._patches(pupil * self._axial_phase(z), radius, dx) for z in zs], axis=1)
        count = self.profile.n_sites
        shape = cube.shape[1:]
        index = np.unravel_index(cube.reshape(count, -1).argmax(1), shape)
        rows = np.arange(count)
        peak = np.log(np.maximum(cube[(rows,) + index].astype(float), 1e-30))
        correction = np.zeros_like(peak)
        boundary = np.zeros(count, dtype=bool)
        positions = []
        for dim, (loc, length) in enumerate(zip(index, shape, strict=True)):
            inside = (loc > 0) & (loc < length - 1)
            boundary |= ~inside
            before, after = list(index), list(index)
            before[dim] = np.maximum(loc - 1, 0)
            after[dim] = np.minimum(loc + 1, length - 1)
            left = np.log(np.maximum(cube[(rows,) + tuple(before)].astype(float), 1e-30))
            right = np.log(np.maximum(cube[(rows,) + tuple(after)].astype(float), 1e-30))
            curvature = left - 2.0 * peak + right
            delta = np.divide(
                0.5 * (left - right), curvature, out=np.zeros_like(peak), where=inside & (curvature < 0)
            )
            correction += 0.25 * (right - left) * delta
            positions.append(loc - length // 2 + delta)
        z, row, col = positions
        xyz = np.column_stack((dx * col, -dx * row, dz * z))
        xyz[:, :2] += self.profile.target_xy_um
        heights = np.exp(peak + correction) / self.magic_peak
        if not extended and boundary.any():
            wide_xyz, wide_heights, wide_boundary = self._wells(pupil, extended=True)
            xyz[boundary] = wide_xyz[boundary]
            heights[boundary] = wide_heights[boundary]
            boundary[boundary] = wide_boundary[boundary]
        return xyz, heights, boundary

    def _camera_signal(self, pupil: np.ndarray, *, rear: bool) -> np.ndarray:
        p = self.profile
        nfft = self.d * 8
        direction = -1 if rear else 1
        sample = (direction * (np.arange(2 * p.ccd_side) - p.ccd_side)) % nfft
        offset = _phasor(direction * np.pi * self.axis / nfft)
        shifted = pupil * offset[:, None] * offset[None, :]
        field = forward_unshifted_subgrid(shifted, nfft, sample, sample)
        intensity = np.abs(field) ** 2
        signal = intensity.reshape(p.ccd_side, 2, p.ccd_side, 2).sum(axis=(1, 3))
        return signal * np.float32(self._camera_gain / (4.0 * self.d**2))


@dataclass
class Propagation:
    """Lazy evaluation of atom plane, pre-chamber CCD, and post-chamber CCD."""

    model: PostChamberOptics
    state: PathState
    upstream: np.ndarray
    commanded_power: float
    lcvr_offset: float

    @property
    def power_pd(self) -> float:
        return self.commanded_power * self.state.upstream_power

    @cached_property
    def main_pupil(self) -> np.ndarray:
        m, s = self.model, self.state
        pupil = m._field_operator(
            self.upstream, m.basis, m.aperture,
            s.main_curvature_rad, s.main_field_coma_rad, s.main_vignetting, rear=False,
        )
        phase = np.einsum("k,kij->ij", s.main_z, m.basis) + s.outer_rad * m.annulus
        return pupil * m.aperture * _phasor(phase)

    @cached_property
    def atom_field(self) -> np.ndarray:
        return _forward(self.main_pupil) * self.model._half_step

    @cached_property
    def rear_in(self) -> np.ndarray:
        return _forward(self.atom_field * self.model._half_step)

    @cached_property
    def rear_pupil(self) -> np.ndarray:
        m, s = self.model, self.state
        basis = m._oriented_basis(s.angle_deg, s.pupil_scale)
        aperture = m.rho <= s.na_ratio
        phase = np.einsum("k,kij->ij", s.rear_z, basis)
        collected = self.rear_in * aperture * _phasor(phase)
        pupil = m._field_operator(
            collected, basis, aperture,
            s.rear_curvature_rad, s.rear_field_coma_rad, s.rear_vignetting,
            rear=True, angle_deg=s.angle_deg,
        )
        dx, dy = s.ccd_shift_um
        tilt = (-2.0 * np.pi * PRIMARY_NA / WAVELENGTH_UM) * (m.x * dx + m.y * dy)
        pupil = pupil * _phasor(s.camera_defocus_um * m.kz + tilt)
        pupil *= np.sqrt(s.rear_transmission)
        return pupil

    @cached_property
    def _spot_metrics(self) -> tuple[np.ndarray, np.ndarray]:
        peaks, fraction = self.model._spot_samples(self.main_pupil)
        return peaks / self.model.magic_peak, np.clip(fraction / self.model._reference_fraction, 0.0, 1.0)

    @property
    def depths(self) -> np.ndarray:
        return self._spot_metrics[0]

    @property
    def strehl(self) -> np.ndarray:
        return self._spot_metrics[1]

    @cached_property
    def _well_metrics(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return self.model._wells(self.main_pupil)

    @property
    def centers_um(self) -> np.ndarray:
        return self._well_metrics[0]

    @property
    def well_depths(self) -> np.ndarray:
        return self._well_metrics[1]

    @property
    def well_at_boundary(self) -> np.ndarray:
        return self._well_metrics[2]

    @cached_property
    def _post_signal(self) -> np.ndarray:
        return self.model._camera_signal(self.rear_pupil, rear=True)

    @cached_property
    def _pre_signal(self) -> np.ndarray:
        return self.model._camera_signal(self.upstream, rear=False)

    def signal(self, camera: str = "post") -> np.ndarray:
        if camera == "post":
            return self._post_signal
        if camera == "pre":
            return self._pre_signal
        raise ValueError("camera must be 'post' or 'pre'")

    def capture_ccd_image(
        self, camera: str = "post", *, rng: np.random.Generator | None = None, noise: bool = True
    ) -> tuple[NDArray[np.uint16], float]:
        sig = self.signal(camera)
        pd_val = self.power_pd
        if noise:
            if rng is None:
                rng = np.random.default_rng()
            jitter = max(0.0, float(rng.normal(1.0, 0.005)))
            sig = rng.poisson(np.maximum(jitter * sig, 0.0)) + rng.normal(0.0, 2.0, sig.shape)
            pd_val *= jitter
        img = np.clip(np.rint(sig + 50.0), 0, 4095).astype(np.uint16)
        return img, float(pd_val)
