import type { TimeRange } from '../api/types'
import { WEEKDAYS } from '../lib/format'
import { Button } from '.'

/** Editor for weekly ranges (several ranges per day allowed, e.g. split shifts). */
export function WeeklyHours({ value, onChange }: { value: TimeRange[]; onChange: (v: TimeRange[]) => void }) {
  const update = (i: number, patch: Partial<TimeRange>) => onChange(value.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  return (
    <div className="space-y-2">
      {WEEKDAYS.map((day, wd) => {
        const ranges = value.map((r, i) => ({ r, i })).filter(({ r }) => r.weekday === wd)
        return (
          <div key={day} className="flex flex-wrap items-center gap-2 text-sm">
            <span className="w-24 font-medium text-gray-700">{day}</span>
            {ranges.length === 0 && <span className="text-gray-400">Cerrado</span>}
            {ranges.map(({ r, i }) => (
              <span key={i} className="flex items-center gap-1 rounded-lg bg-gray-50 px-2 py-1">
                <input aria-label={`${day} desde`} type="time" value={r.start.slice(0, 5)} onChange={(e) => update(i, { start: e.target.value })}
                  className="rounded border border-gray-300 px-1 py-0.5 text-sm" />
                –
                <input aria-label={`${day} hasta`} type="time" value={r.end.slice(0, 5)} onChange={(e) => update(i, { end: e.target.value })}
                  className="rounded border border-gray-300 px-1 py-0.5 text-sm" />
                <button type="button" aria-label={`Quitar tramo ${day}`} className="text-gray-400 hover:text-red-600"
                  onClick={() => onChange(value.filter((_, j) => j !== i))}>✕</button>
              </span>
            ))}
            <Button size="sm" variant="ghost" aria-label={`Agregar tramo ${day}`}
              onClick={() => onChange([...value, { weekday: wd, start: ranges.length ? '15:00' : '09:00', end: ranges.length ? '19:00' : '13:00' }])}>
              + tramo
            </Button>
          </div>
        )
      })}
    </div>
  )
}
