import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import ts from 'typescript'

const source = await readFile(new URL('../src/triggerGraphData.ts', import.meta.url), 'utf8')
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 } }).outputText
const { eventEvidenceStatus, stageEvidence, graphExamples } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`)

const contract = {
  id: 'contract:1616503313626000061:5036173648', event_type: 'contract_signed', trigger_id: 'T052',
  subject: 'ТЕХНОРЭД', inn: '5036173648', modality: 'review', initial_sample: true,
  description: 'Приобретение оборудования промышленной робототехники для университета',
  identity: { status: 'review' }, observed_at: '2026-12-05T12:00:00Z',
  source: { published_at: '2026-09-15', url: 'https://zakupki.gov.ru/epz/contract/contractCard/common-info.html?reestrNumber=1616503313626000061' },
  display_facts: [{ label: 'Реестровый номер', value: '1616503313626000061' }, { label: 'Цена контракта', value: '4 020 189,32 ₽' }],
}

test('public baseline records retain their fact, plan or review status', () => {
  assert.equal(eventEvidenceStatus(contract).label, 'Требует проверки')
  assert.equal(eventEvidenceStatus({ ...contract, modality: 'fact', identity: { status: 'verified' } }).label, 'Подтверждено')
  assert.equal(eventEvidenceStatus({ ...contract, modality: 'plan' }).label, 'План')
  assert.equal(eventEvidenceStatus({ ...contract, id: 'synthetic:example', modality: 'fact' }).label, 'Учебная запись')
})

test('a signed-contract record does not imply winning, installation, acceptance or cancellation', () => {
  assert.equal(stageEvidence(contract, [contract], 'T052')[0], contract)
  for (const stage of ['T051', 'T102', 'T103', 'T058', 'T059']) assert.deepEqual(stageEvidence(contract, [contract], stage), [])
})

test('stages from another contract of the same company cannot be attached', () => {
  const other = { ...contract, id: 'other-project', trigger_id: 'T103',
    source: { ...contract.source, url: 'https://zakupki.gov.ru/epz/contract/contractCard/common-info.html?reestrNumber=123' },
    display_facts: [{ label: 'Реестровый номер', value: '123' }] }
  assert.deepEqual(stageEvidence(contract, [other], 'T103'), [])
})

test('an explicit project reference links stages only for the same identified company', () => {
  const acceptance = { ...contract, id: 'acceptance', trigger_id: 'T103', modality: 'fact' }
  assert.equal(stageEvidence(contract, [acceptance], 'T103')[0], acceptance)
  assert.deepEqual(stageEvidence(contract, [{ ...acceptance, inn: '0000000000' }], 'T103'), [])
  assert.deepEqual(stageEvidence({ ...contract, inn: null }, [acceptance], 'T103'), [])
})

test('examples come from available records and exclude synthetic observations', () => {
  const debt = { ...contract, id: 'debt:1', event_type: 'tax_debt_appeared', modality: 'fact' }
  const grant = { ...contract, id: 'support:1', event_type: 'grant_support', modality: 'fact' }
  const plan = { ...contract, id: 'project:1', event_type: 'investment_plan', modality: 'plan' }
  const synthetic = { ...debt, id: 'synthetic:1' }
  const examples = graphExamples([synthetic, contract, debt, grant, plan])
  assert.deepEqual(examples.map(item => item.label), ['Контракт', 'Налоги', 'Господдержка', 'План проекта'])
  assert.equal(examples[1].event.id, debt.id)
  assert.deepEqual(graphExamples([]), [])
})
