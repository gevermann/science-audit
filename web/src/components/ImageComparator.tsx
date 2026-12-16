import { useRef, useState } from 'react'
import { ZoomIn, X, Minus, Plus, Expand } from 'lucide-react'

export interface ImageCompareData {
  panel_a_url: string
  panel_a_label: string
  panel_a_note?: string
  panel_b_url: string
  panel_b_label: string
  panel_b_note?: string
  metric?: string
  caption?: string
}

function ZoomableCrop({
  src,
  alt,
  label,
  note,
}: {
  src: string
  alt: string
  label: string
  note?: string
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [zoom, setZoom] = useState(1)

  return (
    <figure className="ic-panel">
      <div className="ic-panel-head">
        <strong>{label}</strong>
        {note && <span>{note}</span>}
      </div>
      <button
        type="button"
        className="ic-img-btn"
        onClick={() => dialog.current?.showModal()}
        aria-label={'Enlarge ' + label}
      >
        <img src={src} alt={alt} loading="lazy" />
        <span className="ic-zoom-hint">
          <ZoomIn size={15} />
        </span>
      </button>
      <dialog ref={dialog} aria-label={label} onClose={() => setZoom(1)}>
        <div className="lightbar">
          <button aria-label="Zoom out" disabled={zoom === 1} onClick={() => setZoom(zoom - 0.5)}>
            <Minus />
          </button>
          <span>{zoom * 100}%</span>
          <button aria-label="Zoom in" disabled={zoom >= 5} onClick={() => setZoom(zoom + 0.5)}>
            <Plus />
          </button>
          <button aria-label="Fit image" onClick={() => setZoom(1)}>
            <Expand />
          </button>
          <button className="ml-auto" aria-label="Close" onClick={() => dialog.current?.close()}>
            <X />
          </button>
        </div>
        <div className="viewport">
          <img
            style={{ width: zoom * 100 + '%', height: zoom * 100 + '%' }}
            src={src}
            alt={alt}
            loading="lazy"
          />
        </div>
        <p>{label}{note ? ' — ' + note : ''}</p>
      </dialog>
    </figure>
  )
}

export function ImageComparator({ data }: { data: ImageCompareData }) {
  const [mode, setMode] = useState<'side' | 'overlay'>('side')
  const [opacity, setOpacity] = useState(50)

  return (
    <div className="ic-box">
      <div className="ic-toolbar">
        <div className="ic-tabs" role="tablist" aria-label="Comparison view">
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'side'}
            className={mode === 'side' ? 'active' : ''}
            onClick={() => setMode('side')}
          >
            Side-by-side
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'overlay'}
            className={mode === 'overlay' ? 'active' : ''}
            onClick={() => setMode('overlay')}
          >
            Fade overlay
          </button>
        </div>
        {data.metric && <div className="ic-metric">{data.metric}</div>}
      </div>

      {mode === 'side' ? (
        <div className="ic-grid">
          <ZoomableCrop
            src={data.panel_a_url}
            alt={data.panel_a_label}
            label={data.panel_a_label}
            note={data.panel_a_note}
          />
          <ZoomableCrop
            src={data.panel_b_url}
            alt={data.panel_b_label}
            label={data.panel_b_label}
            note={data.panel_b_note}
          />
        </div>
      ) : (
        <div className="ic-overlay-stage">
          <div className="ic-overlay-frame">
            <img src={data.panel_a_url} alt={data.panel_a_label} />
            <img
              src={data.panel_b_url}
              alt={data.panel_b_label}
              style={{ opacity: opacity / 100 }}
            />
          </div>
          <label className="ic-slider-row">
            <span>{data.panel_a_label.split('—')[0].trim()}</span>
            <input
              type="range"
              min={0}
              max={100}
              value={opacity}
              onChange={(e) => setOpacity(Number(e.target.value))}
            />
            <span>{data.panel_b_label.split('—')[0].trim()}</span>
          </label>
        </div>
      )}

      {data.caption && (
        <div className="ic-caption">
          <strong>What to look for:</strong> {data.caption}
        </div>
      )}
    </div>
  )
}
