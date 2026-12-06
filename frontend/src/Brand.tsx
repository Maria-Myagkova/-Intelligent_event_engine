export function Brand({ href }: { href?: string }) {
  const content = <>
    <span className="rm-mark" aria-hidden="true" />
    <strong>ПСБ</strong>
    <span className="rm-brand-product">Радар</span>
  </>
  return href ? <a className="rm-brand" href={href}>{content}</a>
    : <span className="rm-brand">{content}</span>
}
