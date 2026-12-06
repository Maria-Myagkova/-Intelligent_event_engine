import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import ts from 'typescript'

const source = await readFile(new URL('../src/api.ts', import.meta.url), 'utf8')
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 } }).outputText
const { sourcePageUrl } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`)

test('FNS archives link to the readable dataset page', () => {
  for (const host of ['file.nalog.ru', 'data.nalog.ru']) {
    assert.equal(sourcePageUrl(`https://${host}/opendata/7707329152-debtam/data-20261125-structure-20181201.zip`),
      'https://www.nalog.gov.ru/opendata/7707329152-debtam/')
  }
})

test('FNS JSON registry endpoints link to their public interfaces', () => {
  assert.equal(sourcePageUrl('https://rmsp.nalog.ru/search-proc.json?query=7707427456&mode=quick'), 'https://rmsp.nalog.ru/search.html')
  assert.equal(sourcePageUrl('https://rmsp-pp.nalog.ru/search-proc.json?query=5036173648'), 'https://rmsp-pp.nalog.ru/')
})

test('article and contract links retain their exact address', () => {
  const url = 'https://zakupki.gov.ru/epz/contract/contractCard/common-info.html?reestrNumber=1616503313626000061'
  assert.equal(sourcePageUrl(url), url)
  assert.equal(sourcePageUrl('https://example.com/article'), 'https://example.com/article')
  assert.equal(sourcePageUrl('https://example.com/archive.zip'), 'https://example.com/archive.zip')
})

test('unsafe and missing source addresses do not produce a link', () => {
  for (const value of [undefined, null, '', 'javascript:alert(1)', 'data:text/html,test', 'broken-url']) {
    assert.equal(sourcePageUrl(value), undefined)
  }
})
