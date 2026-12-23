"""Render the app icon: a 3D clipboard holding a picture. Needs numpy and Pillow.

python scripts/render_icon.py <output folder>    writes icon.png, app.ico and tray.png
"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

F = np.float32
BLUE, WHITE, SKY, GREEN, TEAL, SUN, METAL = range(7)
COLORS = np.array(
    [
        (0.035, 0.13, 0.78),
        (0.93, 0.95, 0.98),
        (0.20, 0.55, 0.96),
        (0.01, 0.30, 0.13),
        (0.05, 0.52, 0.22),
        (1.0, 0.44, 0.01),
        (0.80, 0.84, 0.90),
    ],
    F,
)
ROUGHNESS = np.array([0.28, 0.5, 0.45, 0.4, 0.4, 0.25, 0.16], F)


def box(p, center, half, radius, edge):
    """A plate with rounded corners (radius) and softened edges (edge)."""
    q = p - np.array(center, F)
    x = np.abs(q[:, 0]) - half[0] + radius
    y = np.abs(q[:, 1]) - half[1] + radius
    flat = np.hypot(np.maximum(x, 0), np.maximum(y, 0)) + np.minimum(np.maximum(x, y), 0) - radius
    return extrude(flat, q[:, 2], half[2], edge)


def extrude(flat, z, depth, edge):
    a, b = flat + edge, np.abs(z) - depth + edge
    return np.minimum(np.maximum(a, b), 0) + np.hypot(np.maximum(a, 0), np.maximum(b, 0)) - edge


def triangle(p, peak, base, width, z, depth, edge):
    x, y = np.abs(p[:, 0] - peak[0]), p[:, 1]
    height = peak[1] - base
    length = np.hypot(height, width)
    slope = (x * height + (y - peak[1]) * width) / length
    return extrude(np.maximum(slope, base - y), p[:, 2] - z, depth, edge)


def scene(p, small):
    paper = (0.0, -0.10)
    parts = [
        (box(p, (0, -0.02, 0), (0.84, 0.98, 0.12), 0.20, 0.06), BLUE),
        (box(p, (*paper, 0.13), (0.66, 0.72, 0.05), 0.10, 0.02), WHITE),
        (box(p, (*paper, 0.17), (0.56, 0.61, 0.03), 0.06, 0.015), SKY),
        (triangle(p, (-0.17, 0.12 if small else 0.08), -0.9, 0.80, 0.19, 0.05, 0.025), GREEN),
        (triangle(p, (0.26, -0.20), -0.9, 0.66, 0.225, 0.05, 0.025), TEAL),
        (
            np.linalg.norm(p - np.array((0.27, 0.24, 0.24), F), axis=1) - (0.17 if small else 0.14),
            SUN,
        ),
        (box(p, (0, 0.82, 0.18), (0.40, 0.15, 0.12), 0.09, 0.05), METAL),
    ]
    # The mountains stay inside the picture.
    frame = box(p, (*paper, 0.2), (0.555, 0.605, 0.4), 0.06, 0.01)
    parts[3] = (np.maximum(parts[3][0], frame), GREEN)
    parts[4] = (np.maximum(parts[4][0], frame), TEAL)
    if not small:
        q = p - np.array((0, 0.98, 0.18), F)
        ring = np.hypot(np.hypot(q[:, 0], q[:, 1]) - 0.13, q[:, 2]) - 0.05
        parts.append((ring, METAL))
    distances = np.stack([d for d, _ in parts])
    nearest = distances.argmin(0)
    return distances.min(0), np.array([m for _, m in parts])[nearest]


def march(origin, direction, small, limit, steps=90):
    t = np.zeros(len(origin), F)
    active = np.arange(len(origin))
    hit = np.zeros(len(origin), bool)
    for _ in range(steps):
        d, _ = scene(origin[active] + direction[active] * t[active, None], small)
        done = d < 0.0008
        hit[active[done]] = True
        t[active] += d * 0.95
        active = active[~done & (t[active] < limit)]
        if not len(active):
            break
    return t, hit


def shade(p, view, small):
    e = 0.0015
    offsets = np.array([(1, -1, -1), (-1, -1, 1), (-1, 1, -1), (1, 1, 1)], F)
    normal = sum(o * scene(p + o * e, small)[0][:, None] for o in offsets)
    normal /= np.linalg.norm(normal, axis=1, keepdims=True)
    material = scene(p, small)[1]
    base, rough = COLORS[material], ROUGHNESS[material][:, None]

    light = np.array((-0.50, 0.72, 0.85), F)
    light /= np.linalg.norm(light)
    # Soft shadow: the closest miss along the way to the light sets the darkness.
    shadow, t = np.ones(len(p), F), np.full(len(p), 0.02, F)
    for _ in range(36):
        d = scene(p + normal * 0.004 + light * t[:, None], small)[0]
        shadow = np.minimum(shadow, np.clip(9 * d / t, 0, 1))
        t += np.clip(d, 0.012, 0.12)
    occlusion = np.ones(len(p), F)
    for step in (0.03, 0.07, 0.14, 0.24):
        d = scene(p + normal * step, small)[0]
        occlusion -= (step - d) * (0.9 if step < 0.1 else 0.55)
    occlusion = np.clip(occlusion, 0.25, 1)[:, None]

    diffuse = np.clip(normal @ light, 0, 1)[:, None] * shadow[:, None]
    up = normal[:, 1:2] * 0.5 + 0.5
    ambient = np.array((0.34, 0.36, 0.46), F) * (1 - up) + np.array((0.72, 0.78, 0.92), F) * up
    color = base * (diffuse * np.array((1.75, 1.66, 1.52), F) + ambient * 0.62 * occlusion)

    half = light - view
    half /= np.linalg.norm(half, axis=1, keepdims=True)
    gloss = 2 / rough**3
    shine = np.clip((normal * half).sum(1, keepdims=True), 0, 1) ** gloss
    fresnel = 0.05 + 0.75 * (1 - np.clip(-(normal * view).sum(1, keepdims=True), 0, 1)) ** 4
    bounce = view - 2 * (normal * view).sum(1, keepdims=True) * normal
    # Reflects a bright studio ceiling and a window on the left.
    studio = np.clip(bounce[:, 1:2] * 0.8 + 0.25, 0, 1) ** 2
    metal = (material == METAL)[:, None]
    color = np.where(
        metal, base * (0.28 + 0.95 * studio + diffuse * 0.45) * (0.45 + 0.55 * occlusion), color
    )
    color += (
        shine * shadow[:, None] * np.where(metal, 1.1, 0.42) + fresnel * studio * 0.42 * occlusion
    )
    return color


def render(size, small=False, samples=2):
    n = size * samples
    yaw, pitch = np.radians((-15, 8) if small else (-27, 15))
    turn = np.array([(np.cos(yaw), 0, np.sin(yaw)), (0, 1, 0), (-np.sin(yaw), 0, np.cos(yaw))], F)
    tilt = np.array(
        [(1, 0, 0), (0, np.cos(pitch), -np.sin(pitch)), (0, np.sin(pitch), np.cos(pitch))], F
    )
    to_object = turn @ tilt
    ys, xs = np.mgrid[0:n, 0:n].astype(F)
    zoom = 1.04 if small else 1.14
    x, y = ((xs + 0.5) / n * 2 - 1) * zoom, (1 - (ys + 0.5) / n * 2) * zoom
    y = y + (0.0 if small else 0.045)
    eye = np.array((0, 0, 7), F)
    direction = np.stack([x, y, np.full_like(x, 0)], -1).reshape(-1, 3) - eye
    direction /= np.linalg.norm(direction, axis=1, keepdims=True)
    origin = np.broadcast_to(eye, direction.shape) + direction * 5
    origin, direction = (origin @ to_object.T).astype(F), (direction @ to_object.T).astype(F)
    t, hit = march(origin, direction, small, 4)
    image = np.zeros((n * n, 4), F)
    p = origin[hit] + direction[hit] * t[hit, None]
    color = np.concatenate(
        [
            shade(a, b, small)
            for a, b in zip(np.array_split(p, 8), np.array_split(direction[hit], 8))
        ]
    )
    color = np.clip(color, 0, None)
    color = color * 0.86 * (1 + color / 6) / (1 + color * 0.42)  # soft highlight roll-off
    image[hit, :3], image[hit, 3] = np.clip(color, 0, 1) ** (1 / 2.2), 1
    image = image.reshape(size, samples, size, samples, 4).mean((1, 3))
    alpha = image[..., 3:]
    image[..., :3] = np.divide(
        image[..., :3], alpha, out=np.zeros_like(image[..., :3]), where=alpha > 0
    )
    return Image.fromarray((image * 255 + 0.5).astype(np.uint8), "RGBA")


def main():
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    large = render(512)
    large.save(output / "icon.png", optimize=True)
    # Small sizes get their own simpler, larger drawing instead of a blurry copy.
    simple = render(256, small=True)
    simple.resize((64, 64), Image.LANCZOS).save(output / "tray.png", optimize=True)
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [(simple if n <= 40 else large).resize((n, n), Image.LANCZOS) for n in sizes]
    frames[-1].save(output / "app.ico", sizes=[(n, n) for n in sizes], append_images=frames[:-1])


if __name__ == "__main__":
    main()
