import { computed, onBeforeUnmount, ref, unref, watch, type MaybeRef } from 'vue'

const visitedRouteKeys = new Set<string>()

/**
 * Safely checks whether the user requested reduced motion.
 */
export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false
  }
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}

/**
 * Returns true only on the first visit for `routeKey` when motion is allowed.
 * Subsequent returns to the same route never replay page entrance stagger.
 */
export function shouldAnimateRouteEnter(routeKey: string): boolean {
  if (!routeKey || prefersReducedMotion()) {
    return false
  }
  if (visitedRouteKeys.has(routeKey)) {
    return false
  }
  visitedRouteKeys.add(routeKey)
  return true
}

/**
 * Helper for tests or explicit session resets.
 */
export function resetVisitedMotionKeys(): void {
  visitedRouteKeys.clear()
}

export interface CountUpOptions {
  duration?: number
  decimals?: number
  routeKey?: string
  locale?: string
}

/**
 * Emphasized quartic count-up animation (900ms default).
 * Runs at most once per `routeKey` (instant under prefers-reduced-motion or on revisit).
 */
export function useCountUp(target: MaybeRef<number>, options: CountUpOptions = {}) {
  const duration = options.duration ?? 900
  const decimals = options.decimals ?? 0
  const locale = options.locale ?? 'zh-CN'

  const initialTarget = Number(unref(target)) || 0
  const currentValue = ref<number>(initialTarget)
  let rafId: number | null = null
  let animatedOnce = false

  function stopFrame(): void {
    if (rafId !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(rafId)
      rafId = null
    }
  }

  function runAnimation(toVal: number, force = false): void {
    stopFrame()
    const safeTo = Number.isFinite(toVal) ? toVal : 0

    const canAnimate =
      !prefersReducedMotion() &&
      duration > 0 &&
      typeof requestAnimationFrame === 'function' &&
      typeof performance !== 'undefined'

    if (!canAnimate) {
      currentValue.value = safeTo
      return
    }

    if (!force && options.routeKey) {
      const countKey = `count:${options.routeKey}`
      if (visitedRouteKeys.has(countKey)) {
        currentValue.value = safeTo
        return
      }
      visitedRouteKeys.add(countKey)
    } else if (!force && animatedOnce) {
      currentValue.value = safeTo
      return
    }

    animatedOnce = true
    const startVal = 0
    const startTime = performance.now()
    const easeOutQuart = (t: number): number => 1 - Math.pow(1 - t, 4)

    const tick = (now: number): void => {
      const progress = Math.min(1, (now - startTime) / duration)
      currentValue.value = startVal + (safeTo - startVal) * easeOutQuart(progress)
      if (progress < 1) {
        rafId = requestAnimationFrame(tick)
      } else {
        currentValue.value = safeTo
        rafId = null
      }
    }

    currentValue.value = startVal
    rafId = requestAnimationFrame(tick)
  }

  // Trigger once on creation
  runAnimation(initialTarget, false)

  watch(
    () => unref(target),
    (nextVal) => {
      const num = Number(nextVal)
      if (!Number.isFinite(num)) {
        currentValue.value = 0
        return
      }
      if (!animatedOnce) {
        runAnimation(num, false)
      } else {
        stopFrame()
        currentValue.value = num
      }
    },
  )

  onBeforeUnmount(() => {
    stopFrame()
  })

  const displayValue = computed<string>(() =>
    currentValue.value.toLocaleString(locale, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    }),
  )

  return {
    currentValue,
    displayValue,
    replay: () => runAnimation(Number(unref(target)) || 0, true),
  }
}
