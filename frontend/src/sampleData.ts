import type { EventCard } from './radarData'

export const sampleMode = new URLSearchParams(window.location.search).get('data') !== 'live'

const companies = {
  takt: { name: 'ООО «Роботакт»', inn: '0000000101', category: 'small', okved_main: '28.99' },
  axis: { name: 'ООО «Ось и Цикл»', inn: '0000000102', category: 'small', okved_main: '28.99' },
  vector: { name: 'ООО «Вектор Ячейки»', inn: '0000000103', category: 'medium', okved_main: '33.20' },
  contour: { name: 'ООО «Модуль Контур»', inn: '0000000104', category: 'small', okved_main: '27.12' },
  sigma: { name: 'ООО «Сигма Прибор»', inn: '0000000105', category: 'micro', okved_main: '26.51' },
}

type SampleCompany = typeof companies[keyof typeof companies]
const robotics = 'Промышленная робототехника'

function stamp(today: string, daysAgo: number, time: string) {
  const date = new Date(`${today}T${time}:00+03:00`)
  date.setUTCDate(date.getUTCDate() - daysAgo)
  return date.toISOString()
}

export function sampleEvents(today: string): EventCard[] {
  function companyEvent({
    id, company, eventType, daysAgo, time, source, description, industry, facts, proof,
  }: {
    id: string
    company: SampleCompany
    eventType: string
    daysAgo: number
    time: string
    source: string
    description: string
    industry: string
    facts: EventCard['display_facts']
    proof: string
  }): EventCard {
    const observed = stamp(today, daysAgo, time)
    return {
      id: 'sample:' + id, lane: 'ready', event_type: eventType, subject: company.name,
      inn: company.inn, description, modality: 'fact', period: null, observed_at: observed,
      source: { name: source, url: null, published_at: observed },
      display_facts: [{ label: 'Отрасль', value: industry }, ...facts],
      review_reasons: [], identity: { status: 'verified', company, evidence: [] },
      evidence: [{ quote: proof }],
    }
  }

  function award(id: string, company: SampleCompany, daysAgo: number, time: string, equipment: string, amount: string) {
    return companyEvent({
      id, company, daysAgo, time, eventType: 'tender_awarded', industry: robotics,
      source: 'Синтетический протокол закупки',
      description: `В протоколе закупки ${equipment} победителем признано ${company.name} (ИНН ${company.inn}). Цена предложения составляет ${amount}.`,
      facts: [{ label: 'Предмет закупки', value: equipment }, { label: 'Цена предложения', value: amount },
        { label: 'Стадия', value: 'Победитель определён, ожидается подписание' }],
      proof: 'Подписание контракта ожидается в течение пяти рабочих дней. Предусмотрено обеспечение исполнения контракта.',
    })
  }

  function termination(id: string, company: SampleCompany, daysAgo: number, time: string, industry: string, breach: string, amount: string) {
    return companyEvent({
      id, company, daysAgo, time, eventType: 'contract_cancelled', industry,
      source: 'Синтетическое решение о расторжении',
      description: `Контракт расторгнут по решению заказчика в связи с нарушением поставщиком ${breach}. Сумма контракта составляет ${amount}.`,
      facts: [{ label: 'Сумма контракта', value: amount }, { label: 'Причина', value: breach },
        { label: 'Стадия', value: 'Опубликовано решение заказчика' }],
      proof: 'Открытые сведения об обжаловании отсутствуют. Статус решения следует уточнить до нового предложения.',
    })
  }

  const programDate = stamp(today, 0, '08:28')
  const reviewDate = stamp(today, 0, '08:15')
  const newsDate = stamp(today, 12, '15:20')
  return [
    termination('contract-risk', companies.contour, 0, '09:42', 'Промышленная автоматизация',
      'сроков поставки шкафов управления', '11 400 000 ₽'),
    award('robot-procurement', companies.takt, 0, '09:36', 'промышленных роботов для обслуживания станков', '24 600 000 ₽'),
    termination('quality-risk', companies.sigma, 0, '09:05', 'Приборостроение',
      'требований к качеству измерительных модулей', '5 800 000 ₽'),
    award('welding-cell', companies.axis, 0, '08:54', 'роботизированной ячейки для сварки', '17 250 000 ₽'),
    {
      id: 'sample:support', lane: 'market', event_type: 'support_program', subject: 'Программа модернизации производств',
      inn: null, modality: 'fact', description: 'Открыт приём заявок на софинансирование проектов по внедрению роботизированных линий.',
      period: null, observed_at: programDate,
      source: { name: 'Синтетическая публикация об отраслевой программе', url: null, published_at: programDate },
      display_facts: [{ label: 'Кому доступна', value: 'Производственные предприятия с проектом внедрения' },
        { label: 'Что уточнить', value: 'Требования к заявителю и состав допустимых расходов' }],
      review_reasons: [], identity: { status: 'not_applicable', evidence: [] },
    },
    {
      id: 'sample:review', lane: 'review', event_type: 'procurement_notice', subject: 'Оснащение участка упаковки',
      inn: null, modality: 'plan', description: 'Опубликовано извещение на поставку упаковочного комплекса. Приём заявок продолжается.',
      period: null, observed_at: reviewDate,
      source: { name: 'Синтетическое извещение о закупке', url: null, published_at: reviewDate },
      display_facts: [{ label: 'Начальная цена', value: '8 900 000 ₽' }],
      review_reasons: ['Победитель и условия подписанного контракта пока неизвестны.'],
      identity: { status: 'unresolved', evidence: [] },
    },
    award('palletizing-cell', companies.vector, 1, '16:15', 'роботизированной ячейки для паллетирования', '19 800 000 ₽'),
    award('robot-assembly', companies.takt, 4, '14:10', 'промышленных роботов для сборки узлов', '12 100 000 ₽'),
    {
      id: 'sample:expansion', lane: 'review', event_type: 'business_expansion', subject: companies.sigma.name,
      inn: companies.sigma.inn, modality: 'plan', description: 'Компания сообщила о планах расширить выпуск измерительных приборов.',
      period: null, observed_at: newsDate,
      source: { name: 'Синтетическая публикация компании', url: null, published_at: newsDate },
      display_facts: [{ label: 'Отрасль', value: 'Приборостроение' }],
      review_reasons: ['Уточнить стадию проекта и наличие утверждённого бюджета.'],
      identity: { status: 'verified', company: companies.sigma, evidence: [] },
    },
    award('robotic-inspection', companies.vector, 18, '11:40', 'роботизированной ячейки для контроля качества', '15 200 000 ₽'),
  ]
}
