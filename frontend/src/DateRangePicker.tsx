import { useId, useLayoutEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'

export type DateRange = { from: string; to: string }
type Boundary = keyof DateRange

const rangeFormatter = new Intl.DateTimeFormat('ru-RU', {
  timeZone: 'Europe/Moscow', day: 'numeric', month: 'short', year: 'numeric',
})
const monthFormatter = new Intl.DateTimeFormat('ru-RU', { month: 'long', year: 'numeric', timeZone: 'UTC' })
const dayFormatter = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'full', timeZone: 'UTC' })
const weekdays = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const periods = [[0, 'За всё время'], [1, 'Сегодня'], [7, 'За 7 дней'], [30, 'За 30 дней']] as const
export type PeriodDays = (typeof periods)[number][0]

function rangeLabel({ from, to }: DateRange) {
  return rangeFormatter.formatRange(new Date(from), new Date(to))
}

const toDate = (iso: string) => new Date(`${iso}T00:00:00Z`)
const isoDay = (date: Date) => date.toISOString().split('T')[0]
const displayDay = (iso: string) => iso.split('-').reverse().join('.')
const supported = (year: number) => year >= 1 && year <= 9999

function parseDay(value: string) {
  const parts = /^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$/.exec(value.trim())
    ?? /^(\d{2})(\d{2})(\d{4})$/.exec(value.trim())
  if (!parts) return null
  const iso = `${parts[3]}-${parts[2].padStart(2, '0')}-${parts[1].padStart(2, '0')}`
  const date = toDate(iso)
  return supported(date.getUTCFullYear()) && isoDay(date) === iso ? iso : null
}

function shiftedDay(iso: string, offset: number) {
  const date = toDate(iso)
  date.setUTCDate(date.getUTCDate() + offset)
  return supported(date.getUTCFullYear()) ? isoDay(date) : iso
}

function shiftedMonth(iso: string, offset: number) {
  const date = toDate(`${iso.slice(0, 7)}-01`)
  date.setUTCMonth(date.getUTCMonth() + offset)
  return supported(date.getUTCFullYear()) ? isoDay(date) : iso
}

export function DateRangePicker<T extends number = PeriodDays>({ value, days: preset, fallback, today, onApply, onPreset, options }: {
  value: DateRange | null
  days: T
  fallback: DateRange
  today: string
  onApply: (value: DateRange) => void
  onPreset: (value: T) => void
  options?: readonly (readonly [T, string])[]
}) {
  const presets = options ?? (periods as readonly (readonly [number, string])[])
  const dialogTitle = useId()
  const dialog = useRef<HTMLDialogElement>(null)
  const calendar = useRef<HTMLDivElement>(null)
  const focusCalendarDay = useRef(false)
  const [draft, setDraft] = useState({ from: displayDay(fallback.from), to: displayDay(fallback.to) })
  const [active, setActive] = useState<Boundary>('from')
  const [cursorDay, setCursorDay] = useState(fallback.from)
  const [error, setError] = useState('')

  const from = parseDay(draft.from)
  const to = parseDay(draft.to)
  const monthStart = toDate(`${cursorDay.slice(0, 7)}-01`)
  const firstOffset = (monthStart.getUTCDay() + 6) % 7
  const days = Array.from({ length: 42 }, (_, index) => {
    const date = new Date(monthStart)
    date.setUTCDate(index + 1 - firstOffset)
    return date
  })

  useLayoutEffect(() => {
    if (!focusCalendarDay.current) return
    focusCalendarDay.current = false
    calendar.current?.querySelector<HTMLButtonElement>('[tabindex="0"]')?.focus()
  }, [cursorDay])

  function open() {
    const period = value ?? fallback
    setDraft({ from: displayDay(period.from), to: displayDay(period.to) })
    setActive('from')
    setCursorDay(period.from)
    setError('')
    dialog.current?.showModal()
  }

  function focusBoundary(boundary: Boundary) {
    setActive(boundary)
    const iso = parseDay(draft[boundary])
    if (iso) setCursorDay(iso)
  }

  function editBoundary(boundary: Boundary, input: string) {
    setDraft(current => ({ ...current, [boundary]: input }))
    setError('')
    const iso = parseDay(input)
    if (iso) setCursorDay(iso)
  }

  function selectDay(iso: string) {
    const text = displayDay(iso)
    if (active === 'from') {
      setDraft(current => ({ from: text, to: to && to >= iso ? current.to : '' }))
      setActive('to')
    } else {
      setDraft(current => from && iso < from
        ? { from: text, to: current.from }
        : { ...current, to: text })
    }
    if (iso !== cursorDay) focusCalendarDay.current = true
    setCursorDay(iso)
    setError('')
  }

  function navigateDays(event: KeyboardEvent<HTMLButtonElement>) {
    const offsets: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }
    const next = event.key in offsets ? shiftedDay(cursorDay, offsets[event.key])
      : event.key === 'PageUp' ? shiftedMonth(cursorDay, -1)
      : event.key === 'PageDown' ? shiftedMonth(cursorDay, 1)
      : null
    if (!next) return
    event.preventDefault()
    if (next === cursorDay) return
    focusCalendarDay.current = true
    setCursorDay(next)
  }

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!from || !to) {
      setError('Введите обе даты в формате ДД.ММ.ГГГГ.')
      dialog.current?.querySelector<HTMLInputElement>(from ? '[name="to"]' : '[name="from"]')?.focus()
      return
    }
    if (from > to) {
      setError('Дата окончания должна быть не раньше начала.')
      dialog.current?.querySelector<HTMLInputElement>('[name="to"]')?.focus()
      return
    }
    onApply({ from, to })
    dialog.current?.close()
  }

  return <>
    <button className="rm-secondary rm-period-button" type="button" aria-haspopup="dialog"
      aria-label={`Период: ${value ? rangeLabel(value) : presets.find(([days]) => days === preset)?.[1]}`} onClick={open}>
      <span>{value ? rangeLabel(value) : presets.find(([days]) => days === preset)?.[1]}</span>
      <span className="rm-catalog-chevron" aria-hidden="true" />
    </button>
    <dialog className="rm-dialog rm-range-dialog" ref={dialog} aria-labelledby={dialogTitle}>
      <header className="rm-toolbar">
        <h2 id={dialogTitle}>Выбрать период</h2>
        <button className="rm-secondary rm-close" type="button" aria-label="Закрыть" onClick={() => dialog.current?.close()}>×</button>
      </header>
      <form className="rm-range-form" onSubmit={apply}>
        <div className="rm-range-content">
          <div className="rm-inline" role="group" aria-label="Готовые периоды">
            {presets.map(([days, label]) => <button key={days} className="rm-secondary" type="button"
              aria-pressed={!value && days === preset} onClick={() => { onPreset(days as T); dialog.current?.close() }}>
              {label}
            </button>)}
          </div>
          <div className="rm-range-fields">
            {(['from', 'to'] as const).map(boundary => <label key={boundary} data-active={active === boundary}>
              <span>{boundary === 'from' ? 'Начало' : 'Конец'}</span>
              <input name={boundary} type="text" inputMode="numeric" autoComplete="off" placeholder="ДД.ММ.ГГГГ"
                maxLength={10} value={draft[boundary]} aria-invalid={Boolean(error)}
                aria-label={boundary === 'from' ? 'Начало периода' : 'Конец периода'}
                aria-describedby={error ? 'range-error' : undefined}
                onFocus={() => focusBoundary(boundary)}
                onChange={event => editBoundary(boundary, event.target.value)}
                onBlur={() => {
                  const iso = parseDay(draft[boundary])
                  if (iso) setDraft(current => ({ ...current, [boundary]: displayDay(iso) }))
                }} />
            </label>)}
          </div>
          {error && <p id="range-error" className="rm-range-error" role="alert">{error}</p>}
          <div className="rm-calendar" ref={calendar} role="group" aria-label="Календарь">
            <div className="rm-calendar-head">
              <button type="button" className="rm-secondary" aria-label="Предыдущий месяц"
                disabled={shiftedMonth(cursorDay, -1) === cursorDay}
                onClick={() => setCursorDay(shiftedMonth(cursorDay, -1))}>‹</button>
              <strong aria-live="polite">{monthFormatter.format(monthStart)}</strong>
              <button type="button" className="rm-secondary" aria-label="Следующий месяц"
                disabled={shiftedMonth(cursorDay, 1) === cursorDay}
                onClick={() => setCursorDay(shiftedMonth(cursorDay, 1))}>›</button>
            </div>
            <div className="rm-calendar-grid">
              {weekdays.map(day => <span className="rm-calendar-weekday" key={day} aria-hidden="true">{day}</span>)}
              {days.map(date => {
                const iso = isoDay(date)
                const selected = iso === from || iso === to
                return <button key={iso} type="button" className="rm-calendar-day" aria-label={dayFormatter.format(date)}
                  aria-pressed={selected} aria-current={iso === today ? 'date' : undefined}
                  data-date={iso} data-adjacent={date.getUTCMonth() !== monthStart.getUTCMonth()}
                  data-interior={Boolean(from && to && iso > from && iso < to)}
                  tabIndex={iso === cursorDay ? 0 : -1} disabled={!supported(date.getUTCFullYear())}
                  onKeyDown={navigateDays} onClick={() => selectDay(iso)}>
                  {date.getUTCDate()}
                </button>
              })}
            </div>
            <p className="rm-calendar-hint" aria-live="polite">
              {active === 'from' ? 'Выберите дату начала' : 'Выберите дату окончания'}
            </p>
          </div>
        </div>
        <div className="rm-inline rm-range-actions">
          <button type="button" className="rm-secondary" onClick={() => dialog.current?.close()}>Отмена</button>
          <button type="submit" className="rm-primary">Применить</button>
        </div>
      </form>
    </dialog>
  </>
}
