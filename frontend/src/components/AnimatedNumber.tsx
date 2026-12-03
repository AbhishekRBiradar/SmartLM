import { useEffect, useRef, useState } from 'react'

export function AnimatedNumber({
  value,
  decimals = 0,
  suffix = '',
}: {
  value: number | undefined | null
  decimals?: number
  suffix?: string
}) {
  const [display, setDisplay] = useState(0)
  const prevRef = useRef(0)

  useEffect(() => {
    if (value === undefined || value === null || Number.isNaN(value)) return
    const start = prevRef.current
    const end = value
    const duration = 520
    const startTime = performance.now()
    let raf = 0

    const tick = (now: number) => {
      const elapsed = Math.min(1, (now - startTime) / duration)
      const eased = 1 - Math.pow(1 - elapsed, 3)
      const current = start + (end - start) * eased
      setDisplay(current)
      if (elapsed < 1) {
        raf = requestAnimationFrame(tick)
      } else {
        prevRef.current = end
      }
    }

    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [value])

  if (value === undefined || value === null) return <>—</>
  const formatted = decimals > 0 ? display.toFixed(decimals) : Math.round(display).toString()
  return (
    <>
      {formatted}
      {suffix}
    </>
  )
}
