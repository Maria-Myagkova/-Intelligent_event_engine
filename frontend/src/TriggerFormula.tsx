const identifier = '[a-zA-Z][a-zA-Z0-9_]*(?:-\\d+)?'
const formulaTokens = new RegExp(
  `(${identifier}\\s+/\\s+${identifier}|COUNT_DISTINCT|SUM|${identifier}|>=|<=|(?<=\\s)-(?=\\s))`,
  'g',
)
const symbols: Record<string, string> = { SUM: '∑', '>=': '≥', '<=': '≤', '-': '−' }

function Variable({ value }: { value: string }) {
  const match = /^(.*?)_(t(?:-\d+)?|(?:prev)?\d+[dm]|LTM|YoY|pp)$/.exec(value)
  if (!match) return <>{value.replaceAll('_', ' ')}</>
  const [, name, index] = match
  return <>{name.replaceAll('_', ' ')}<sub>{index.replace('-', '−')}</sub></>
}

export function TriggerFormula({ formula }: { formula: string }) {
  return <span className="rm-trigger-formula">
    {formula.split('; ').map((line, lineIndex) => <span key={lineIndex}>
      {line.split(formulaTokens).map((token, index) => {
        if (index % 2 === 0) return token
        if (token === 'COUNT_DISTINCT') return <span key={index}>Число уникальных значений</span>
        if (Object.hasOwn(symbols, token)) return <span key={index}>{symbols[token]}</span>
        const [numerator, denominator] = token.split(/\s+\/\s+/)
        if (!denominator) return <Variable key={index} value={numerator} />
        return <span key={index} className="rm-formula-fraction">
          <span><Variable value={numerator} /></span>
          <span className="rm-formula-divider"> / </span>
          <span><Variable value={denominator} /></span>
        </span>
      })}
    </span>)}
  </span>
}
