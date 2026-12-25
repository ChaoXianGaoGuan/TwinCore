"""Phase-only 256-level quantized WGS SLM hologram synthesis (standalone)."""
from __future__ import annotations

from math import factorial, gcd
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy.fft import fft, fft2, fftshift, ifft2, ifftshift
from scipy.ndimage import convolve1d

from .protocol import ZERNIKE_MODES

FFTPrecision = Literal["float64", "float32"]

_WGS_ITERATIONS = 25
_PHASE_LEVELS = 256
_PHASE_STEP = 2.0 * np.pi / _PHASE_LEVELS
_PHASE_PHASORS = np.exp(1j * (_PHASE_STEP * np.arange(_PHASE_LEVELS))).astype(np.complex64)
_PHASE_PHASORS.setflags(write=False)

# SLM inter-pixel phase crosstalk kernel (3-tap Gaussian, sigma=0.34 px)
_CROSSTALK_KERNEL = np.exp(-0.5 * (np.arange(-1, 2) / 0.34) ** 2)
_CROSSTALK_KERNEL /= _CROSSTALK_KERNEL.sum()


def forward_field(
    pupil: NDArray, fft_size: int, *, fft_precision: FFTPrecision = "float64"
) -> NDArray:
    """Pad compact pupil about optical axis and propagate to focus."""
    height, width = pupil.shape
    if fft_precision == "float32":
        rows = (np.arange(height) - height // 2) % fft_size
        cols = (np.arange(width) - width // 2) % fft_size
        padded = np.zeros((fft_size, fft_size), dtype=np.complex64)
        padded[np.ix_(rows, cols)] = pupil
        return fftshift(fft2(padded, overwrite_x=True, workers=1))
    start_row = fft_size // 2 - height // 2
    start_col = fft_size // 2 - width // 2
    padded = np.zeros((fft_size, fft_size), dtype=pupil.dtype)
    padded[start_row : start_row + height, start_col : start_col + width] = pupil
    return fftshift(fft2(ifftshift(padded), workers=1))


def forward_unshifted_subgrid(
    pupil: NDArray, size: int, output_rows: NDArray, output_cols: NDArray
) -> NDArray[np.complex64]:
    """Separable partial 2D FFT for fast sub-grid detector / WGS sampling."""
    horizontal = fft(pupil.astype(np.complex64, copy=False), n=size, axis=1, workers=1)
    vertical = fft(horizontal[:, output_cols].T, n=size, axis=1, workers=1)
    return vertical[:, output_rows].T


def zernike_basis(
    radius: NDArray[np.float64],
    angle: NDArray[np.float64],
    aperture: NDArray[np.bool_],
) -> NDArray[np.float64]:
    """Unit-RMS Noll j=4..11 Zernike polynomials on the unit circular pupil."""
    modes = []
    for degree, order in ZERNIKE_MODES:
        abs_order = abs(order)
        radial = np.zeros_like(radius)
        for term in range((degree - abs_order) // 2 + 1):
            coeff = (-1) ** term * factorial(degree - term) / (
                factorial(term)
                * factorial((degree + abs_order) // 2 - term)
                * factorial((degree - abs_order) // 2 - term)
            )
            radial += coeff * radius ** (degree - 2 * term)
        if order < 0:
            radial *= np.sin(abs_order * angle)
        elif order > 0:
            radial *= np.cos(order * angle)
        rms_factor = np.sqrt((degree + 1) * (2 if order else 1))
        modes.append(np.where(aperture, rms_factor * radial, 0.0))
    return np.stack(modes)


class FocalGrid:
    """Calibrated target site positions in centered FFT coordinates."""

    def __init__(
        self,
        grid_shape: tuple[int, int],
        pupil_diameter_px: int,
        fft_size: int,
        site_spacing_px: int,
        ccd_shape: tuple[int, int],
    ) -> None:
        rows, cols = grid_shape
        height, width = ccd_shape
        self.grid_shape = grid_shape
        self.pupil_diameter_px = pupil_diameter_px
        self.fft_size = fft_size
        self.site_spacing_px = site_spacing_px
        self.ccd_shape = ccd_shape

        center = fft_size // 2
        row_offsets = np.arange(rows) * site_spacing_px - ((rows - 1) * site_spacing_px) // 2
        col_offsets = np.arange(cols) * site_spacing_px - ((cols - 1) * site_spacing_px) // 2
        col_grid, row_grid = np.meshgrid(col_offsets, row_offsets)
        row_offsets = row_grid.ravel()
        col_offsets = col_grid.ravel()
        self.target_rows = center + row_offsets
        self.target_cols = center + col_offsets


class Hologram:
    """WGS hologram synthesizer with 8-bit quantization, crosstalk and direct phase export."""

    def __init__(
        self,
        grid: FocalGrid,
        rng: np.random.Generator,
        *,
        fft_precision: FFTPrecision = "float32",
    ) -> None:
        self._fft_precision = fft_precision
        self._fft_size = grid.fft_size
        self._targets = (grid.target_rows, grid.target_cols)
        diameter = grid.pupil_diameter_px
        start = self._fft_size // 2 - diameter // 2
        self._pupil_slice = slice(start, start + diameter)

        if fft_precision == "float32":
            center = self._fft_size // 2
            stride = gcd(self._fft_size, grid.site_spacing_px)
            self._inverse_size = self._fft_size // stride
            target_rows = (grid.target_rows - center) % self._fft_size
            target_cols = (grid.target_cols - center) % self._fft_size
            self._inverse_targets = (target_rows // stride, target_cols // stride)
            n_cols = grid.grid_shape[1]
            self._wgs_rows = target_rows[::n_cols]
            self._wgs_cols = target_cols[:n_cols]
            shift = 2j * np.pi * (diameter // 2) / self._fft_size
            self._wgs_centering = (
                np.exp(shift * self._wgs_rows)[:, None] * np.exp(shift * self._wgs_cols)
            ).astype(np.complex64)
            pupil_indices = np.arange(start, start + diameter) - center
            periodic_indices = pupil_indices % self._inverse_size
            self._inverse_pupil = np.ix_(periodic_indices, periodic_indices)
            row_residue = target_rows[0] % stride
            col_residue = target_cols[0] % stride
            self._inverse_carrier = None
            if row_residue or col_residue:
                carrier = 2j * np.pi * pupil_indices / self._fft_size
                self._inverse_carrier = (
                    np.exp(carrier * row_residue)[:, None] * np.exp(carrier * col_residue)
                )

        axis = (np.arange(diameter) + 0.5 - diameter / 2) / (diameter / 2)
        x, y = np.meshgrid(axis, -axis)
        radius = np.hypot(x, y)
        aperture = radius <= 1.0
        self._incident = np.where(aperture, np.exp(-(radius / 0.75) ** 2), 0.0)
        self._pupil_x, self._pupil_y = x, y
        self._aperture = aperture
        self.zernike_basis = zernike_basis(radius, np.arctan2(y, x), aperture)

        n_sites = grid.target_rows.size
        amplitudes = np.ones(n_sites)
        phases = rng.uniform(0.0, 2.0 * np.pi, n_sites)
        for _ in range(_WGS_ITERATIONS):
            base_phase = self._phase_from_targets(amplitudes * np.exp(1j * phases))
            site_field = self._wgs_site_field(self._slm_field(base_phase))
            site_amplitudes = np.abs(site_field)
            gains = site_amplitudes.mean() / np.maximum(
                site_amplitudes, site_amplitudes.mean() * 1e-12
            )
            amplitudes *= gains**0.65
            amplitudes /= amplitudes.mean()
            phases = np.angle(site_field)

        self._frozen_targets = amplitudes * np.exp(1j * phases)
        self._frozen_targets.setflags(write=False)
        self._last_weights: NDArray[np.float64] | None = None
        self._base_phase = np.empty_like(self._incident)

    def _wgs_site_field(self, pupil: NDArray) -> NDArray:
        if self._fft_precision == "float64":
            return forward_field(pupil, self._fft_size)[self._targets]
        field = forward_unshifted_subgrid(pupil, self._fft_size, self._wgs_rows, self._wgs_cols)
        return (field * self._wgs_centering).ravel()

    def _phase_from_targets(self, targets: NDArray[np.complex128]) -> NDArray[np.float64]:
        if self._fft_precision == "float32":
            focal_field = np.zeros((self._inverse_size, self._inverse_size), dtype=np.complex64)
            focal_field[self._inverse_targets] = targets
            pupil = ifft2(focal_field, overwrite_x=True, workers=1)
            compact_pupil = pupil[self._inverse_pupil].astype(np.complex128)
            if self._inverse_carrier is not None:
                compact_pupil *= self._inverse_carrier
            return np.angle(compact_pupil)
        focal_field = np.zeros((self._fft_size, self._fft_size), dtype=np.complex128)
        focal_field[self._targets] = targets
        pupil = fftshift(ifft2(ifftshift(focal_field), workers=1))
        return np.angle(pupil[self._pupil_slice, self._pupil_slice])

    def addressed_phase(
        self,
        weights: NDArray[np.float64],
        zernike_coeffs: NDArray[np.float64],
        *,
        tilt_phase: NDArray[np.float64] | None = None,
        phase_map_uint8: NDArray[np.uint8] | None = None,
    ) -> NDArray[np.float64]:
        """Compute the continuous phase addressed onto the SLM screen (radians)."""
        if phase_map_uint8 is not None:
            arr = np.asarray(phase_map_uint8, dtype=np.float64)
            if arr.shape != self._incident.shape:
                raise ValueError(f"phase_map_uint8 must have shape {self._incident.shape}")
            return arr * _PHASE_STEP
        if not np.array_equal(weights, self._last_weights):
            target_amplitudes = np.sqrt(weights / weights.mean())
            self._base_phase = self._phase_from_targets(target_amplitudes * self._frozen_targets)
            self._last_weights = weights.copy()
        phase = self._base_phase + np.einsum("k,kij->ij", zernike_coeffs, self.zernike_basis)
        if tilt_phase is not None:
            phase = phase + tilt_phase
        return phase

    def slm_phase_uint8(
        self,
        weights: NDArray[np.float64],
        zernike_coeffs: NDArray[np.float64],
        *,
        tilt_phase: NDArray[np.float64] | None = None,
        phase_map_uint8: NDArray[np.uint8] | None = None,
    ) -> NDArray[np.uint8]:
        """Return the exact 8-bit (0..255) grayscale SLM phase map displayed on hardware."""
        if phase_map_uint8 is not None:
            return np.asarray(phase_map_uint8, dtype=np.uint8).copy()
        phase = self.addressed_phase(weights, zernike_coeffs, tilt_phase=tilt_phase)
        levels = np.rint(phase / _PHASE_STEP).astype(np.int32) % _PHASE_LEVELS
        return levels.astype(np.uint8)

    def pupil_field(
        self,
        weights: NDArray[np.float64],
        zernike_coeffs: NDArray[np.float64],
        *,
        front_zernike_drift: tuple[float, ...] | None = None,
        beam_shift_norm: tuple[float, float] = (0.0, 0.0),
        slm_lut_nonlinearity: float = 0.0,
        tilt_phase: NDArray[np.float64] | None = None,
        phase_map_uint8: NDArray[np.uint8] | None = None,
    ) -> NDArray[np.complexfloating]:
        """Return complex optical field exiting the SLM + upstream aberrations."""
        phase = self.addressed_phase(
            weights, zernike_coeffs, tilt_phase=tilt_phase, phase_map_uint8=phase_map_uint8
        )
        incident = self._incident
        if beam_shift_norm != (0.0, 0.0):
            dx, dy = beam_shift_norm
            radius = np.hypot(self._pupil_x - dx, self._pupil_y - dy)
            incident = np.where(self._aperture, np.exp(-(radius / 0.75) ** 2), 0.0)
        pupil = self._slm_field(phase, incident=incident, slm_lut_nonlinearity=slm_lut_nonlinearity)
        if front_zernike_drift is not None and any(front_zernike_drift):
            front_phase = np.einsum("k,kij->ij", front_zernike_drift, self.zernike_basis)
            pupil *= np.exp(1j * front_phase)
        return pupil

    def _slm_field(
        self,
        phase: NDArray[np.float64],
        *,
        incident: NDArray[np.float64] | None = None,
        slm_lut_nonlinearity: float = 0.0,
    ) -> NDArray[np.complexfloating]:
        quantized_levels = np.rint(phase / _PHASE_STEP)
        fast = self._fft_precision == "float32"
        if fast and not slm_lut_nonlinearity:
            addresses = quantized_levels.astype(np.int32) % _PHASE_LEVELS
            phasor = _PHASE_PHASORS[addresses]
        else:
            quantized_phase = quantized_levels * _PHASE_STEP
            if slm_lut_nonlinearity:
                quantized_phase += slm_lut_nonlinearity * np.sin(quantized_phase)
            phasor = np.exp(1j * quantized_phase)
            if fast:
                phasor = phasor.astype(np.complex64)
        blurred = convolve1d(phasor, _CROSSTALK_KERNEL, axis=0, mode="nearest")
        blurred = convolve1d(blurred, _CROSSTALK_KERNEL, axis=1, mode="nearest")
        if incident is None:
            incident = self._incident
        if fast:
            return blurred * np.divide(incident, np.abs(blurred), dtype=np.float32)
        return incident * np.exp(1j * np.angle(blurred))
