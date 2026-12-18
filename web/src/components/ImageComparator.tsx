import { useRef, useState } from 'react'
import { ZoomIn, X, Minus, Plus, Expand } from 'lucide-react'

export interface ImageCompareAlign {
  a_w: number
  a_h: number
  b_w: number
  b_h: number
  /** 2x3 SVG affine matrix mapping panel B native pixels -> panel A native pixels: [a, b, c, d, tx, ty] */
  matrix: [number, number, number, number, number, number]
  /** Human-readable alignment disclosure, e.g. "Aligned for overlay · scale 0.91× · shift (−38, +4 px)" */
  note?: string
}

export interface ImageCompareData {
  panel_a_url: string
  panel_a_label: string
  panel_a_note?: string
  panel_b_url: string
  panel_b_label: string
  panel_b_note?: string
  metric?: string
  caption?: string
  align?: ImageCompareAlign
  overlay_aligned?: boolean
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
  const canOverlay = Boolean(data.align) || data.overlay_aligned !== false
  const [mode, setMode] = useState<'side' | 'overlay'>('side')
  const [opacity, setOpacity] = useState(50)
  const [useAlign, setUseAlign] = useState(true)

  const activeMode = canOverlay ? mode : 'side'
  const align = data.align

  return (
    <div className="ic-box">
      <div className="ic-toolbar">
        <div className="ic-tabs" role="tablist" aria-label="Comparison view">
          <button
            type="button"
            role="tab"
            aria-selected={activeMode === 'side'}
            className={activeMode === 'side' ? 'active' : ''}
            onClick={() => setMode('side')}
          >
            Side-by-side
          </button>
          {canOverlay && (
            <button
              type="button"
              role="tab"
              aria-selected={activeMode === 'overlay'}
              className={activeMode === 'overlay' ? 'active' : ''}
              onClick={() => setMode('overlay')}
            >
              Fade overlay
            </button>
          )}
        </div>
        {data.metric && <div className="ic-metric">{data.metric}</div>}
      </div>

      {activeMode === 'side' ? (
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
          {align ? (
            <div
              className="ic-overlay-frame ic-overlay-frame-svg"
              style={{ aspectRatio: `${align.a_w} / ${align.a_h}` }}
            >
              <svg
                viewBox={`0 0 ${align.a_w} ${align.a_h}`}
                className="ic-overlay-svg"
                role="img"
                aria-label={`${data.panel_a_label} overlaid with ${data.panel_b_label}`}
              >
                <image
                  href={data.panel_a_url}
                  x={0}
                  y={0}
                  width={align.a_w}
                  height={align.a_h}
                  preserveAspectRatio="none"
                />
                <image
                  href={data.panel_b_url}
                  x={0}
                  y={0}
                  width={useAlign ? align.b_w : align.a_w}
                  height={useAlign ? align.b_h : align.a_h}
                  preserveAspectRatio={useAlign ? 'none' : 'xMidYMid meet'}
                  transform={useAlign ? `matrix(${align.matrix.join(' ')})` : undefined}
                  opacity={opacity / 100}
                />
              </svg>
            </div>
          ) : (
            <div className="ic-overlay-frame">
              <img src={data.panel_a_url} alt={data.panel_a_label} />
              <img
                src={data.panel_b_url}
                alt={data.panel_b_label}
                style={{ opacity: opacity / 100 }}
              />
            </div>
          )}
          <label className="ic-slider-row">
            <span>{data.panel_a_label.split(/[—·]/)[0].trim()}</span>
            <input
              type="range"
              min={0}
              max={100}
              value={opacity}
              onChange={(e) => setOpacity(Number(e.target.value))}
            />
            <span>{data.panel_b_label.split(/[—·]/)[0].trim()}</span>
          </label>
          {align && (
            <div className="ic-align-bar">
              <span>{useAlign ? (align.note ?? 'Aligned for overlay (original unaltered crops)') : 'Showing original unaligned framing'}</span>
              <button
                type="button"
                className="ic-align-toggle"
                onClick={() => setUseAlign((v) => !v)}
              >
                {useAlign ? 'Show raw framing' : 'Align overlap'}
              </button>
            </div>
          )}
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
