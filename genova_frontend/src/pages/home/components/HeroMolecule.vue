<template>
  <canvas ref="canvas" class="hero-molecule" aria-hidden="true" />
</template>

<script setup lang="ts">
// A still 3D ball-and-stick molecule (imatinib) for the home hero. It only moves when touched: it leans toward the pointer,
// can be dragged round like a turntable, and coasts briefly after release. Drawn on demand, so nothing runs while it is at rest.
import { onBeforeUnmount, onMounted, ref } from 'vue'

type Atom = [el: string, x: number, y: number, z: number]
type Bond = [from: number, to: number, order: number]

const ATOMS: Atom[] = [
  ['C', -3.809, -4.472, 0.244], ['C', -2.569, -3.631, 0.096], ['C', -1.324, -4.277, 0.06], ['C', -0.146, -3.543, -0.058],
  ['C', -0.184, -2.15, -0.146], ['N', 1.059, -1.49, -0.267], ['C', 1.295, -0.13, -0.349], ['O', 0.47, 0.774, -0.301],
  ['C', 2.734, 0.24, -0.479], ['C', 3.188, 1.389, 0.175], ['C', 4.531, 1.761, 0.087], ['C', 5.438, 0.991, -0.66],
  ['C', 6.893, 1.41, -0.772], ['N', 7.539, 1.625, 0.532], ['C', 7.724, 0.371, 1.296], ['C', 8.828, -0.57, 0.752],
  ['N', 10.125, 0.114, 0.605], ['C', 11.124, -0.771, 0.015], ['C', 9.972, 1.348, -0.188], ['C', 8.861, 2.27, 0.372],
  ['C', 4.969, -0.144, -1.337], ['C', 3.625, -0.518, -1.25], ['C', -1.425, -1.505, -0.116], ['C', -2.634, -2.221, -0.008],
  ['N', -3.885, -1.584, 0.072], ['C', -4.294, -0.259, 0.197], ['N', -3.432, 0.733, 0.433], ['C', -3.925, 1.974, 0.545],
  ['C', -5.26, 2.267, 0.439], ['C', -6.098, 1.195, 0.205], ['C', -7.559, 1.332, 0.079], ['C', -8.432, 0.324, 0.511],
  ['C', -9.813, 0.474, 0.388], ['C', -10.297, 1.642, -0.174], ['N', -9.505, 2.641, -0.612], ['C', -8.166, 2.458, -0.482],
  ['N', -5.62, -0.067, 0.094],
]
const BONDS: Bond[] = [
  [0, 1, 1], [1, 2, 1], [2, 3, 1], [3, 4, 1], [4, 5, 1], [5, 6, 1], [6, 7, 2], [6, 8, 1], [8, 9, 1], [9, 10, 1], [10, 11, 1],
  [11, 12, 1], [12, 13, 1], [13, 14, 1], [14, 15, 1], [15, 16, 1], [16, 17, 1], [16, 18, 1], [18, 19, 1], [11, 20, 1], [20, 21, 1],
  [4, 22, 1], [22, 23, 1], [23, 24, 1], [24, 25, 1], [25, 26, 1], [26, 27, 1], [27, 28, 1], [28, 29, 1], [29, 30, 1], [30, 31, 1],
  [31, 32, 1], [32, 33, 1], [33, 34, 1], [34, 35, 1], [29, 36, 1], [23, 1, 1], [36, 25, 1], [21, 8, 1], [35, 30, 1], [19, 13, 1],
]
const W = 600, H = 360, FOCAL = 900, REST_X = 0.2, REST_Y = 0.3
const RADIUS: Record<string, number> = { C: 0.38, N: 0.36, O: 0.35 }
const SCALE = Math.min(22, (W / 2 - 24) / Math.max(...ATOMS.map(([, x, y, z]) => Math.hypot(x, y, z))))

const canvas = ref<HTMLCanvasElement>()
let frame = 0

onMounted(() => {
  const el = canvas.value
  const ctx = el?.getContext('2d')
  if (!el || !ctx) return
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  el.width = W * dpr
  el.height = H * dpr
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

  // colours come from the theme, so the drawing follows it
  const theme = getComputedStyle(document.documentElement)
  const action = theme.getPropertyValue('--action-primary-rgb').trim()
  const hover = theme.getPropertyValue('--action-hover-rgb').trim()
  const text = theme.getPropertyValue('--text-primary-rgb').trim()
  const rgb = (value: string, alpha = 1) => `rgb(${value} / ${alpha})`
  const atomColour: Record<string, string> = { C: action, N: '255 255 255', O: text }
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')

  const tilt = (value: number) => Math.min(REST_X + 0.15, Math.max(REST_X - 0.15, value))
  let baseY = REST_Y, baseX = REST_X          // where it rests
  let angleY = baseY, angleX = baseX          // where it is drawn
  let targetY = baseY, targetX = baseX        // where it is heading
  let spinY = 0, spinX = 0                    // speed left over from a drag
  let drag: { x: number; y: number } | null = null

  const draw = () => {
    const cy = Math.cos(angleY), sy = Math.sin(angleY), cx = Math.cos(angleX), sx = Math.sin(angleX)
    const points = ATOMS.map(([element, x, y, z]) => {
      const x1 = x * cy + z * sy, z1 = -x * sy + z * cy, y1 = y * cx - z1 * sx, z2 = y * sx + z1 * cx
      const k = FOCAL / (FOCAL - z2 * SCALE)
      return { element, X: W / 2 + x1 * SCALE * k, Y: H / 2 + y1 * SCALE * k, Z: z2, k }
    })
    ctx.clearRect(0, 0, W, H)
    const halo = ctx.createRadialGradient(W / 2, H / 2, 10, W / 2, H / 2, H / 2)
    halo.addColorStop(0, rgb(action, 0.07))
    halo.addColorStop(1, rgb(action, 0))
    ctx.fillStyle = halo
    ctx.fillRect(0, 0, W, H)
    ctx.fillStyle = rgb(action, 0.045)
    ctx.beginPath()
    ctx.ellipse(W / 2, H / 2 + 98, 155, 10, 0, 0, Math.PI * 2)
    ctx.fill()

    const zs = points.map(p => p.Z), zMin = Math.min(...zs), zSpan = Math.max(0.01, Math.max(...zs) - zMin)
    const depth = (z: number) => (z - zMin) / zSpan
    const items = [
      ...BONDS.map(([i, j, order]) => ({ z: (points[i].Z + points[j].Z) / 2 - 0.01, bond: [points[i], points[j]] as const, order, atom: null })),
      ...points.map(p => ({ z: p.Z, bond: null, order: 0, atom: p })),
    ].sort((a, b) => a.z - b.z)
    ctx.lineCap = 'round'
    for (const item of items) {
      if (item.bond) {
        const [a, b] = item.bond
        const dx = b.X - a.X, dy = b.Y - a.Y, length = Math.hypot(dx, dy) || 1, nx = -dy / length, ny = dx / length
        ctx.strokeStyle = rgb(text, 0.28 + depth(item.z) * 0.35)
        ctx.lineWidth = (item.order === 2 ? 2.4 : 3.8) * a.k
        for (const offset of item.order === 2 ? [-2.8, 2.8] : [0]) {
          ctx.beginPath()
          ctx.moveTo(a.X + nx * offset, a.Y + ny * offset)
          ctx.lineTo(b.X + nx * offset, b.Y + ny * offset)
          ctx.stroke()
        }
      } else if (item.atom) {
        const p = item.atom, r = (RADIUS[p.element] ?? 0.4) * SCALE * p.k, d = depth(p.Z), base = atomColour[p.element] ?? hover
        const ball = ctx.createRadialGradient(p.X - r * 0.35, p.Y - r * 0.4, r * 0.1, p.X, p.Y, r)
        ball.addColorStop(0, 'rgb(255 255 255 / .95)')
        ball.addColorStop(0.45, p.element === 'N' ? rgb(action, 0.35) : rgb(base, 0.55 + d * 0.45))
        ball.addColorStop(1, p.element === 'N' ? rgb(action, 0.75) : rgb(base === action ? hover : text, 0.75 + d * 0.25))
        ctx.fillStyle = ball
        ctx.beginPath()
        ctx.arc(p.X, p.Y, r, 0, Math.PI * 2)
        ctx.fill()
      }
    }
  }

  // one frame; asks for another only while something is still moving
  const tick = () => {
    frame = 0
    if (!drag) {
      if (Math.abs(spinY) + Math.abs(spinX) > 0.0005) {
        baseY += spinY
        targetY += spinY
        const next = tilt(baseX + spinX)
        targetX += next - baseX
        baseX = next
        spinY *= 0.92
        spinX *= 0.92
      } else {
        spinY = spinX = 0
      }
      angleY += (targetY - angleY) * 0.07
      angleX += (targetX - angleX) * 0.07
    }
    draw()
    const moving = Math.abs(targetY - angleY) + Math.abs(targetX - angleX) + Math.abs(spinY) + Math.abs(spinX) > 0.0005
    if (moving && !drag) wake()
  }
  const wake = () => { if (!frame) frame = requestAnimationFrame(tick) }

  const onMove = (event: PointerEvent) => {
    if (drag) {
      spinY = (event.clientX - drag.x) * 0.012
      spinX = (event.clientY - drag.y) * 0.012
      drag.x = event.clientX
      drag.y = event.clientY
      baseY += spinY
      baseX = tilt(baseX + spinX)
      angleY = targetY = baseY
      angleX = targetX = baseX
    } else {
      if (reducedMotion.matches) return
      const box = el.getBoundingClientRect()
      targetY = baseY + ((event.clientX - box.left) / box.width - 0.5) * 0.5
      targetX = baseX + ((event.clientY - box.top) / box.height - 0.5) * 0.16
    }
    wake()
  }
  const onLeave = () => { if (!drag) { targetY = baseY; targetX = baseX; wake() } }
  const onDown = (event: PointerEvent) => { el.setPointerCapture(event.pointerId); drag = { x: event.clientX, y: event.clientY }; spinY = spinX = 0 }
  const onUp = () => {
    drag = null
    if (reducedMotion.matches) spinY = spinX = 0
    wake()
  }
  el.addEventListener('pointermove', onMove)
  el.addEventListener('pointerleave', onLeave)
  el.addEventListener('pointerdown', onDown)
  el.addEventListener('pointerup', onUp)
  el.addEventListener('pointercancel', onUp)
  draw()
})

onBeforeUnmount(() => cancelAnimationFrame(frame))   // the listeners go away with the canvas
</script>

<style scoped>
.hero-molecule { display: block; width: 100%; max-width: 600px; height: auto; aspect-ratio: 600 / 360; margin-left: auto; cursor: grab; touch-action: none; }
.hero-molecule:active { cursor: grabbing; }
</style>
