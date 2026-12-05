import type { EventCard } from './radarData'

// Each entry represents one dated public announcement, with its own source URL.
const publications = [
  {
    id: 'technored-redweld',
    title: 'TECHNORED опубликовал результаты испытаний REDWELD PRO',
    event_type: 'deployment',
    subject: 'ТЕХНОРЭД',
    inn: '5036173648',
    date: '2026-09-09',
    publisher: 'TECHNORED',
    url: 'https://technored.ru/keysy/proizvoditelnost-7-robotizatsiya-mnogoprokhodnoy-svarki-na-redweld-pro/',
    description: 'По данным TECHNORED, при испытаниях REDWELD PRO выполнил 15 швов за 35 минут. Ручная сварка того же объёма заняла около четырёх часов.',
    facts: [{ label: 'Время работы комплекса', value: '35 минут' }, { label: 'Число швов', value: 15 }],
  },
  {
    id: 'technored-rededucation',
    title: 'Ячейку REDEDUCATION PRO включили в реестр промышленной продукции',
    event_type: 'product_registry',
    subject: 'ТЕХНОРЭД',
    inn: '5036173648',
    date: '2026-07-16',
    publisher: 'TECHNORED',
    url: 'https://technored.ru/news/robotizatsiya-nachinaetsya-v-vuzakh-pervaya-stolichnaya-robosistema-voshla-v-reestr-minpromtorga/',
    description: 'TECHNORED сообщил о включении серийной учебной роботизированной ячейки REDEDUCATION PRO в реестр российской промышленной продукции Минпромторга.',
    facts: [{ label: 'Оборудование', value: 'REDEDUCATION PRO' }],
  },
  {
    id: 'photomechanics-deal',
    title: '«Корпорация Робототехники» приобрела долю в группе «Фотомеханика»',
    event_type: 'capital_change',
    subject: 'Корпорация Робототехники',
    inn: null,
    date: '2026-09-18',
    publisher: 'Центр развития базовых отраслей промышленности',
    url: 'https://crp.gov.ru/news/korporatsiya-robototekhniki-formiruet-divizion-skladskoy-robotizatsii-i-logistiki-na-baze-gruppy-kom/',
    description: 'Центр сообщил о покупке 51% группы «Фотомеханика». Корпорация формирует на её базе направление складской роботизации и логистики.',
    facts: [{ label: 'Доля, указанная в публикации', value: '51%' }],
  },
]

export const marketPublications: EventCard[] = publications.map(row => ({
  id: `market:${row.id}`,
  lane: 'market',
  title: row.title,
  event_type: row.event_type,
  subject: row.subject,
  inn: row.inn,
  description: row.description,
  modality: 'fact',
  period: null,
  observed_at: `${row.date}T00:00:00+03:00`,
  source: { name: row.publisher, url: row.url, published_at: `${row.date}T00:00:00+03:00`, published_at_precision: 'day' },
  display_facts: row.facts,
  review_reasons: [],
  identity: { evidence: [] },
}))
