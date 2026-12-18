import { onBeforeUnmount, onMounted, ref, shallowRef, watch, type CSSProperties, type Ref } from 'vue'

// Clip to the visible viewport and the workbench's nested scrolling panels.
function visibleRect(node: HTMLElement, area: DOMRect) {
  let { left, top, right, bottom } = node.getBoundingClientRect()
  for (let parent = node.parentElement; parent; parent = parent.parentElement) {
    const { overflowX, overflowY } = getComputedStyle(parent)
    if (overflowX === 'visible' && overflowY === 'visible') continue
    const bounds = parent.getBoundingClientRect()
    if (overflowX !== 'visible') {
      left = Math.max(left, bounds.left)
      right = Math.min(right, bounds.right)
    }
    if (overflowY !== 'visible') {
      top = Math.max(top, bounds.top)
      bottom = Math.min(bottom, bounds.bottom)
    }
  }
  left = Math.max(left, area.left)
  right = Math.min(right, area.right)
  top = Math.max(top, area.top)
  bottom = Math.min(bottom, area.bottom)
  if (left >= right || top >= bottom) return
  return new DOMRect(left - area.left, top - area.top, right - left, bottom - top)
}

// Keep the evidence and the control in view together. The arrow still points at the control.
function placement(name: string, node: HTMLElement, area: DOMRect, rect: DOMRect, side?: string) {
  if (['protein-box', 'protein-save'].includes(name) && rect.left > 560) return { rect, side: 'lower-left' }
  if (name.endsWith('-dashboard')) {
    const menu = node.closest<HTMLElement>('[role=menu]')
    const bounds = menu && visibleRect(menu, area)
    return { rect: bounds || rect, side: area.width >= 760 ? 'left' : 'bottom' }
  }
  if (name === 'tp-sort') {
    const th = node.closest('th')
    const header = th && visibleRect(th, area)
    if (header) return { rect: new DOMRect(rect.x, header.y, rect.width, header.height), side: 'above' }
  }
  if (name === 'delete-count' || name === 'delete-submit') return { rect, side: 'above' }
  if (name === 'delete-results' && area.width < 760) return { rect, side: 'above' }
  if (name === 'sg-results' || name === 'delete-results') {
    const actions = node.parentElement && visibleRect(node.parentElement, area)
    return { rect: actions && actions.width < area.width / 2 ? actions : rect, side: 'left' }
  }
  if (name === 'delete-fragment') return { rect, side: 'right' }
  if (['tp-docked', 'tp-optimize'].includes(name))
    return { rect, side: 'bottom' }
  if (name === 'tp-pick') {
    const row = node.closest('tr') as HTMLElement | null
    const bounds = row && visibleRect(row, area)
    const protect = bounds && bounds.top > 125 ? bounds : rect
    return { rect: new DOMRect(rect.x, protect.y, rect.width, protect.height), side: 'above' }
  }
  const selector = name === 'tp-prepare' ? 'section'
    : name === 'delete-site' ? 'aside' : '.workbench-form, .submit-panel'
  const panel = node.closest<HTMLElement>(selector)
  const bounds = panel && visibleRect(panel, area)
  if (bounds && bounds.width < area.width * 0.69) {
    const edge = bounds.left > area.width - bounds.right ? 'left' : 'right'
    return { rect: new DOMRect(bounds.x, rect.y, bounds.width, rect.height), side: edge }
  }
  if (name === 'delete-site') side = 'right'
  if (/^(protein-(start|prepared|box|save|surfgen)|sg-(advanced|submit)|tp-(pre|prepare|submit))$/.test(name)) side = 'left'
  return { rect, side }
}

function placeTip(area: DOMRect, target: DOMRect | undefined, tip: HTMLElement, prefer?: string) {
  const margin = 12, gap = 14
  const width = Math.min(area.height < 340 ? 530 : 332, area.width - 2 * margin)
  const room = area.height - 2 * margin
  let left = (area.width - width) / 2, top = margin, maxHeight = room
  let arrowX = '', arrowY = '', rotation = ''
  if (target) {
    const x = target.left + target.width / 2, y = target.top + target.height / 2
    const height = Math.min((tip.firstElementChild ?? tip).scrollHeight + 2, room)
    const above = target.top - margin - gap, below = area.height - target.bottom - margin - gap
    const fitsLeft = target.left >= width + gap + margin && !(prefer === 'right' && area.width - target.right >= width + gap + margin)
    const fitsRight = area.width - target.right >= width + gap + margin
    // At the pose review steps the area immediately below the toolbar contains the ligand.
    if (prefer === 'lower-left' && fitsLeft) {
      left = margin
      top = room + margin - height
    } else if (prefer === 'bottom' && below > 90) {
      maxHeight = Math.min(room, below)
      top = area.height - margin - Math.min(height, maxHeight)
      left = area.width - width - margin
    } else if ((!fitsLeft && !fitsRight) || (Math.max(above, below) >= height && !(prefer === 'left' && fitsLeft || prefer === 'right' && fitsRight))) {
      left = Math.max(margin, Math.min(x - width / 2, area.width - width - margin))
      const after = !(prefer === 'above' && above >= height) && (below >= height || below >= above)
      maxHeight = Math.max(0, after ? below : above)
      top = after ? target.bottom + gap : target.top - gap - Math.min(height, maxHeight)
      arrowX = Math.max(20, Math.min(x - left, width - 20)) + 'px'
      arrowY = after ? '0' : '100%'
      rotation = after ? '45deg' : '225deg'
    } else {
      left = fitsLeft ? target.left - width - gap : target.right + gap
      top = Math.max(margin, Math.min(y - height / 2, area.height - height - margin))
      arrowX = fitsLeft ? '100%' : '0'
      arrowY = Math.max(20, Math.min(y - top, height - 20)) + 'px'
      rotation = fitsLeft ? '135deg' : '315deg'
    }
  }
  return { left: left + 'px', top: top + 'px', width: width + 'px', maxHeight: maxHeight + 'px',
    '--arrow-x': arrowX, '--arrow-y': arrowY, '--rotation': rotation }
}

export function useSpotlight(name: () => string, layer: Ref<HTMLElement | null>, tip: Ref<HTMLElement | null>, side?: () => string | undefined) {
  const anchor = shallowRef<HTMLElement>()
  const inspecting = ref(false)
  const portal = shallowRef<HTMLElement>(document.body)
  const visible = ref(false)
  const bubble = ref<CSSProperties>()
  let frame = 0
  let reveal = true
  let settleUntil = 0

  function measure() {
    frame = 0
    if (!layer.value || !tip.value) return
    const node = Array.from(document.querySelectorAll<HTMLElement>(`[data-tour="${CSS.escape(name())}"]`))
      .find(el => el.getClientRects().length && !el.closest('[inert],[aria-hidden="true"]') && getComputedStyle(el).visibility === 'visible')
    const target = node instanceof HTMLDetailsElement ? node.querySelector('summary') ?? undefined : node
    inspecting.value = !target && !!document.querySelector('[role="dialog"][aria-modal="true"]:not(.workspace-auxiliary), [role="dialog"][data-state="open"], [role="alertdialog"]')
    if (target !== anchor.value) {
      if (anchor.value) sizes.unobserve(anchor.value)
      anchor.value = target
      if (target) sizes.observe(target)
      settleUntil = performance.now() + 900
      reveal = true
    }

    // Native modal dialogs live above every z-index on body.
    const host = target?.closest<HTMLDialogElement>('dialog[open]') ?? document.querySelector<HTMLDialogElement>('dialog[open]:not(:has([data-chapter]))') ?? document.body
    if (portal.value !== host) {
      portal.value = host
      schedule()
      return
    }
    const viewport = window.visualViewport
    const header = document.querySelector('[data-tour-header]')
    const top = Math.max(viewport?.offsetTop ?? 0, header?.getBoundingClientRect().bottom ?? 0)
    const area = new DOMRect(viewport?.offsetLeft ?? 0, top, viewport?.width ?? document.documentElement.clientWidth,
      (viewport ? viewport.offsetTop + viewport.height : window.innerHeight) - top)
    Object.assign(layer.value.style, { top: top + 'px', left: area.left + 'px', width: area.width + 'px', height: area.height + 'px' })
    if (target) {
      const bounds = visibleRect(target, area)
      const clipped = !bounds || bounds.height + 2 < Math.min(target.offsetHeight, area.height)
        || bounds.width + 2 < Math.min(target.offsetWidth, area.width)
      if (reveal && name() === 'tp-sort')
        target.closest('th')?.scrollIntoView({ block: 'nearest', inline: 'center', behavior: 'instant' })
      if (clipped && (reveal || performance.now() < settleUntil))
        target.scrollIntoView({ block: area.height < 380 ? 'start' : 'center', inline: 'nearest', behavior: 'instant' })
      reveal = false
    }
    // Keep a narrow touch keyboard from hiding the entire tip behind a tall form group.
    const detail = target && target.offsetHeight + 300 > area.height
      ? target.querySelector<HTMLElement>('[data-tour-compact]') || target.querySelector<HTMLElement>(':focus') || target.querySelector<HTMLElement>('[role=group], input') : null
    const rect = target && visibleRect(detail || target, area)
    visible.value = !!rect
    const position = target && rect ? placement(name(), target, area, rect, side?.() || target.dataset.tourSide) : undefined
    bubble.value = placeTip(area, position?.rect, tip.value, position?.side)
  }

  function schedule() {
    if (!frame) frame = requestAnimationFrame(measure)
  }
  function locate() {
    reveal = true
    schedule()
  }
  const sizes = new ResizeObserver(schedule)
  const changes = new MutationObserver(records => {
    if (records.some(record => !layer.value?.contains(record.target))) schedule()
  })
  watch(name, locate)
  onMounted(() => {
    changes.observe(document.body, { childList: true, subtree: true, attributes: true,
      attributeFilter: ['data-tour', 'hidden', 'class', 'aria-hidden', 'style', 'open', 'inert', 'disabled'] })
    if (tip.value) sizes.observe(tip.value.firstElementChild ?? tip.value)
    const header = document.querySelector('[data-tour-header]')
    if (header) sizes.observe(header)
    document.addEventListener('scroll', schedule, true)
    document.addEventListener('transitionend', schedule, true)
    window.addEventListener('resize', locate)
    window.visualViewport?.addEventListener('resize', schedule)
    window.visualViewport?.addEventListener('scroll', schedule)
    schedule()
  })
  onBeforeUnmount(() => {
    changes.disconnect()
    sizes.disconnect()
    document.removeEventListener('scroll', schedule, true)
    document.removeEventListener('transitionend', schedule, true)
    window.removeEventListener('resize', locate)
    window.visualViewport?.removeEventListener('resize', schedule)
    window.visualViewport?.removeEventListener('scroll', schedule)
    cancelAnimationFrame(frame)
  })
  return { anchor, portal, visible, bubble, locate, inspecting }
}
