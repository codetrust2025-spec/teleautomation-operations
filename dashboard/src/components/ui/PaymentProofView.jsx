import React, { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { Icon } from './Icon.jsx'
import { FileActions } from './FileActions.jsx'
import './commonActions.css'

/**
 * A proof (payment screenshot, booking screenshot) the same way on every
 * page: a small thumbnail that opens a viewer. A stored proof whose file is
 * gone shows a plain icon instead of the browser's broken-image glyph, and
 * still opens the viewer, which says what is missing.
 *
 * `compact` draws an image icon beside the label instead of the picture (the
 * phone's interview card). The picture still loads, unseen, so a file that is
 * gone shows the same crossed-out icon there.
 */
export function ProofThumb({ src, subject, onOpen, className = 'ops-slot-shot-thumb', label = 'View', compact = false }) {
  const [failed, setFailed] = useState(false)
  return (
    <button
      type="button"
      className={[className, compact ? `${className}--compact` : '', failed ? `${className}--missing` : ''].filter(Boolean).join(' ')}
      onClick={onOpen}
      title={failed ? `${subject.charAt(0).toUpperCase()}${subject.slice(1)} could not be loaded` : `View ${subject}`}
    >
      {compact && !failed && src && <Icon name="image" size={15} strokeWidth={1.9} />}
      {failed || !src
        ? <Icon name="image-off" size={18} />
        : <img src={src} alt="" loading="lazy" onError={() => setFailed(true)} />}
      <span>{label}</span>
    </button>
  )
}

/**
 * The viewer: the image, what it is, and Open original. Escape, the close
 * button and a click outside the panel close it.
 *
 *   title, detail   the header's two lines
 *   src, alt        the image; fileName names it in the footer
 *   closeLabel      the close button's name ('Close')
 *   phoneFullScreen on a phone, the panel is the whole screen
 */
export function ProofViewer({ src, alt, title, detail, fileName, closeLabel = 'Close', label, onClose, className = 'ops-slot-shot-modal', phoneFullScreen = false }) {
  useEffect(() => {
    const closeOnEscape = event => event.key === 'Escape' && onClose()
    document.addEventListener('keydown', closeOnEscape)
    return () => document.removeEventListener('keydown', closeOnEscape)
  }, [onClose])
  return createPortal(
    <div className={[className, 'ui-proof-viewer', phoneFullScreen ? 'ui-proof-viewer--phone-full' : ''].filter(Boolean).join(' ')} role="presentation" onMouseDown={event => event.target === event.currentTarget && onClose()}>
      <section className={`${className}__panel`} role="dialog" aria-modal="true" aria-label={label || title}>
        <header><div><h2>{title}</h2>{detail && <p>{detail}</p>}</div><button type="button" onClick={onClose} aria-label={closeLabel}>&#10005;</button></header>
        <div className={`${className}__image`}><img src={src} alt={alt} /></div>
        <footer><span>{fileName}</span><FileActions openUrl={src} classes={{ open: '' }} /></footer>
      </section>
    </div>,
    document.body,
  )
}

/** Thumbnail and viewer together, for a cell that shows one proof. */
export function PaymentProofView({ src, subject, title, detail, fileName, alt, closeLabel, viewerLabel, thumbClassName, viewerClassName }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <ProofThumb src={src} subject={subject} onOpen={() => setOpen(true)} className={thumbClassName} />
      {open && (
        <ProofViewer
          src={src}
          alt={alt || subject}
          title={title}
          detail={detail}
          fileName={fileName}
          closeLabel={closeLabel}
          label={viewerLabel}
          className={viewerClassName}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  )
}

export default PaymentProofView
