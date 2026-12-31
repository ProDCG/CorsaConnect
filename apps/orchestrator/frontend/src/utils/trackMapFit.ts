/**
 * Pure geometry helpers for auto-cropping, padding, and orienting AC track maps
 * so circuits fill the Lobby TV map panel legibly with pixel-accurate dot projection.
 */

export type MapOrientationMode = 'auto' | 'normal' | 'rotated'

export interface TrackBounds {
    minX: number
    minY: number
    maxX: number
    maxY: number
    width: number
    height: number
}

export interface MapTransform {
    natW: number
    natH: number
    cropX: number
    cropY: number
    cropW: number
    cropH: number
    pad: number
    paddedW: number
    paddedH: number
    rotated: boolean
    outW: number
    outH: number
    renderW: number
    renderH: number
}

export interface TrackMapProjectionInfo {
    width: number | null
    height: number | null
    x_offset: number
    z_offset: number
    scale_factor: number
}

/**
 * Scan RGBA pixel data to find the tight bounding box of the track artwork.
 * Supports both transparent PNGs and opaque solid-background PNGs.
 */
export function computeTightBounds(
    rgba: Uint8ClampedArray,
    width: number,
    height: number
): TrackBounds | null {
    if (width <= 0 || height <= 0 || rgba.length < width * height * 4) {
        return null
    }

    const sampleIdx = (x: number, y: number) => (y * width + x) * 4
    const corners = [
        sampleIdx(0, 0),
        sampleIdx(width - 1, 0),
        sampleIdx(0, height - 1),
        sampleIdx(width - 1, height - 1),
    ]

    const isTransparentBg = corners.some(i => rgba[i + 3] < 240)
    let bgR = 0
    let bgG = 0
    let bgB = 0
    if (!isTransparentBg) {
        for (const i of corners) {
            bgR += rgba[i]
            bgG += rgba[i + 1]
            bgB += rgba[i + 2]
        }
        bgR /= corners.length
        bgG /= corners.length
        bgB /= corners.length
    }

    const stride = width > 2048 ? 2 : 1
    let minX = width
    let minY = height
    let maxX = -1
    let maxY = -1

    for (let y = 0; y < height; y += stride) {
        const rowOffset = y * width * 4
        for (let x = 0; x < width; x += stride) {
            const i = rowOffset + x * 4
            const a = rgba[i + 3]
            if (a <= 20) continue
            if (!isTransparentBg) {
                const diff =
                    Math.abs(rgba[i] - bgR) +
                    Math.abs(rgba[i + 1] - bgG) +
                    Math.abs(rgba[i + 2] - bgB)
                if (diff <= 36) continue
            }
            if (x < minX) minX = x
            if (y < minY) minY = y
            if (x > maxX) maxX = x
            if (y > maxY) maxY = y
        }
    }

    if (maxX <= minX || maxY <= minY) {
        return null
    }

    return {
        minX,
        minY,
        maxX,
        maxY,
        width: maxX - minX + 1,
        height: maxY - minY + 1,
    }
}

/**
 * Compute optimal crop, uniform padding, optional 90-degree clockwise rotation,
 * and final fitted display dimensions for the given container box.
 */
export function computeOptimalMapTransform(params: {
    natW: number
    natH: number
    bounds: TrackBounds | null
    boxW: number
    boxH: number
    orientationMode?: MapOrientationMode
    padRatio?: number
    rotateGainThreshold?: number
}): MapTransform {
    const {
        natW,
        natH,
        bounds,
        boxW,
        boxH,
        orientationMode = 'auto',
        padRatio = 0.065,
        rotateGainThreshold = 1.15,
    } = params

    const cropX = bounds ? bounds.minX : 0
    const cropY = bounds ? bounds.minY : 0
    const cropW = bounds ? bounds.width : natW
    const cropH = bounds ? bounds.height : natH

    const pad = Math.max(16, Math.round(Math.max(cropW, cropH) * padRatio))
    const paddedW = cropW + pad * 2
    const paddedH = cropH + pad * 2

    const availW = Math.max(160, boxW)
    const availH = Math.max(160, boxH)

    const scaleNormal = Math.min(availW / paddedW, availH / paddedH)
    const scaleRotated = Math.min(availW / paddedH, availH / paddedW)

    let rotated = false
    if (orientationMode === 'rotated') {
        rotated = true
    } else if (orientationMode === 'normal') {
        rotated = false
    } else {
        rotated = scaleRotated > scaleNormal * rotateGainThreshold
    }

    const outW = rotated ? paddedH : paddedW
    const outH = rotated ? paddedW : paddedH
    const fitScale = Math.min(availW / outW, availH / outH)

    return {
        natW,
        natH,
        cropX,
        cropY,
        cropW,
        cropH,
        pad,
        paddedW,
        paddedH,
        rotated,
        outW,
        outH,
        renderW: Math.max(1, Math.floor(outW * fitScale)),
        renderH: Math.max(1, Math.floor(outH * fitScale)),
    }
}

/**
 * Project a 3D AC world coordinate [x, y, z] into percentage coordinates inside
 * the cropped, padded, and optionally 90°-rotated fitted map box.
 */
export function projectWorldToFittedPercent(
    worldPos: [number, number, number],
    mapInfo: TrackMapProjectionInfo,
    transform: MapTransform | null
): { leftPct: number; topPct: number } | null {
    if (
        !mapInfo.width ||
        !mapInfo.height ||
        !mapInfo.scale_factor ||
        mapInfo.width <= 0 ||
        mapInfo.height <= 0
    ) {
        return null
    }

    const [wx, wy, wz] = worldPos
    if (Math.abs(wx) < 0.001 && Math.abs(wy) < 0.001 && Math.abs(wz) < 0.001) {
        return null
    }
    const rawPx = (wx + mapInfo.x_offset) / mapInfo.scale_factor
    const rawPy = (wz + mapInfo.z_offset) / mapInfo.scale_factor

    if (!transform || transform.natW <= 0 || transform.natH <= 0) {
        return {
            leftPct: Math.max(3, Math.min(97, (rawPx / mapInfo.width) * 100)),
            topPct: Math.max(3, Math.min(97, (rawPy / mapInfo.height) * 100)),
        }
    }

    const sx = transform.natW / mapInfo.width
    const sy = transform.natH / mapInfo.height
    const px = rawPx * sx
    const py = rawPy * sy

    const cx = px - transform.cropX + transform.pad
    const cy = py - transform.cropY + transform.pad

    let leftPct: number
    let topPct: number
    if (transform.rotated) {
        leftPct = ((transform.paddedH - cy) / transform.paddedH) * 100
        topPct = (cx / transform.paddedW) * 100
    } else {
        leftPct = (cx / transform.paddedW) * 100
        topPct = (cy / transform.paddedH) * 100
    }

    return {
        leftPct: Math.max(2.5, Math.min(97.5, leftPct)),
        topPct: Math.max(2.5, Math.min(97.5, topPct)),
    }
}
