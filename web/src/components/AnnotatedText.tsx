import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

const DEFAULT_GLOSSARY: Record<string, string> = {
  'standard error of the mean':
    'An estimate of how much a sample average would vary if you repeated the experiment. Adding extra replicates makes this uncertainty bar smaller.',
  'SEM':
    'Standard error of the mean — how tightly a sample average is estimated. Counting a duplicate or midpoint as a real replicate artificially shrinks it.',
  'positive predictive value':
    'Among everyone who gets a positive test result, the share who truly have the condition.',
  'PPV':
    'Positive predictive value — the share of positive test results that are truly positive (not false alarms).',
  'negative predictive value':
    'Among everyone who gets a negative test result, the share who truly do not have the condition.',
  'NPV':
    'Negative predictive value — the share of negative test results that are truly negative (not missed cases).',
  'specificity':
    'How well a test avoids false alarms: the share of healthy people who correctly test negative. 100% specificity means zero false positives.',
  'sensitivity':
    'How well a test catches true cases: the share of people with the condition who correctly test positive.',
  'confusion matrix':
    'The 2×2 table of true positives, false positives, true negatives, and false negatives behind any diagnostic test.',
  'harmonic mean':
    'An average that penalizes lopsided pairs — used for F-scores so a program cannot score high by getting high precision while missing many true cases.',
  'arithmetic mean':
    'The ordinary simple average: add two numbers and divide by two.',
  'F-score':
    'A single 0-to-1 accuracy score combining precision (how many flagged items are real) and recall (how many real items were found), defined as their harmonic mean.',
  'interquartile range':
    'The spread of the middle 50% of values (75th percentile minus 25th percentile) — a standard measure of uncertainty.',
  'IQR':
    'Interquartile range — the distance between the 25th and 75th percentiles, showing how spread out a set of estimates is.',
  'ED50':
    'The dose or protein level needed to produce half of the maximum biological response.',
  'Hill coefficient':
    'A number describing how sharply a gene or response switches on as concentration increases (higher = steeper switch).',
  'qRT-PCR':
    'Quantitative reverse-transcription PCR — a lab assay that measures how actively a gene is expressed by copying its RNA using short DNA primers.',
  'primer':
    'A short custom DNA sequence (typically ~20 letters) that tells a PCR reaction which exact gene to copy and measure.',
  'primers':
    'Short custom DNA sequences (typically ~20 letters each) that tell a PCR reaction which exact gene to copy and measure.',
  'bootstrap':
    'A statistical resampling method that repeatedly refits a model on random subsets of data to measure how uncertain the estimates are.',
  'exosomes':
    'Tiny membrane-wrapped bubbles released by cells to carry proteins and RNA signals to neighboring cells.',
  'exosome':
    'A tiny membrane-wrapped bubble released by a cell to carry proteins and RNA signals to other cells.',
  'myocarditis':
    'Inflammation of the heart muscle, often triggered by viral infections and diagnosed non-invasively with cardiac MRI.',
  'late gadolinium enhancement':
    'A cardiac MRI technique using a contrast dye to highlight scarred or inflamed heart tissue.',
  'somatic mutations':
    'DNA changes acquired in body cells (such as tumors) during a person’s lifetime, rather than inherited from parents.',
  'Hippo pathway':
    'A cell-signaling pathway that controls organ size and cell growth; when disrupted, it can fuel tumor growth through the YAP–TEAD switch.',
  'xenograft':
    'Human tumor cells grown in an experimental mouse to test whether a drug shrinks tumors in a living organism.',
  'transcription factor':
    'A protein that binds DNA to turn specific sets of genes up or down.',
  'ChIP':
    'Chromatin immunoprecipitation — a lab test that identifies which stretches of DNA a protein is physically bound to.',
  'TUNEL':
    'A fluorescence stain that lights up dying (apoptotic) cells under a microscope.',
  'NeuN':
    'A fluorescent antibody marker that stains mature neurons in brain tissue sections.',
  'ZNCC':
    'Zero-mean normalized cross-correlation — a pixel-similarity score from −1 to +1 where values near +1 mean two image patches match almost identically.',
}

function escapeRegExp(s: string) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

interface TipPos {
  top: number
  left: number
  arrowLeft: number
  below: boolean
}

function Term({ term, definition }: { term: string; definition: string }) {
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState<TipPos | null>(null)
  const id = useId()
  const wrapRef = useRef<HTMLSpanElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const tipRef = useRef<HTMLSpanElement>(null)

  useLayoutEffect(() => {
    if (!open) {
      setPos(null)
      return
    }
    const updatePosition = () => {
      const trigger = triggerRef.current
      const tip = tipRef.current
      if (!trigger || !tip) return
      const margin = 12
      const gap = 9
      const vw = window.innerWidth
      const vh = window.innerHeight
      const rect = trigger.getBoundingClientRect()
      const tipRect = tip.getBoundingClientRect()
      const tipW = Math.min(tipRect.width || 300, vw - margin * 2)
      const tipH = tipRect.height || 80

      const centerX = rect.left + rect.width / 2
      const left = Math.max(margin, Math.min(centerX - tipW / 2, vw - tipW - margin))
      const arrowLeft = Math.max(14, Math.min(centerX - left, tipW - 14))

      const fitsAbove = rect.top >= tipH + gap + margin
      const fitsBelow = vh - rect.bottom >= tipH + gap + margin
      const below = !fitsAbove && fitsBelow
      const top = below
        ? Math.min(vh - tipH - margin, rect.bottom + gap)
        : Math.max(margin, rect.top - tipH - gap)

      setPos({ top, left, arrowLeft, below })
    }

    updatePosition()
    window.addEventListener('resize', updatePosition)
    return () => window.removeEventListener('resize', updatePosition)
  }, [open])

  useEffect(() => {
    if (!open) return
    function onDocPointer(e: MouseEvent) {
      if (
        wrapRef.current &&
        !wrapRef.current.contains(e.target as Node) &&
        tipRef.current &&
        !tipRef.current.contains(e.target as Node)
      ) {
        setOpen(false)
      }
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') setOpen(false)
    }
    function onScroll() {
      setOpen(false)
    }
    document.addEventListener('mousedown', onDocPointer)
    document.addEventListener('keydown', onKey)
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      document.removeEventListener('mousedown', onDocPointer)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('scroll', onScroll)
    }
  }, [open])

  return (
    <span
      ref={wrapRef}
      className="term-wrap"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        ref={triggerRef}
        type="button"
        className="term-trigger"
        aria-expanded={open}
        aria-describedby={open ? id : undefined}
        onClick={() => setOpen((v) => !v)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
      >
        {term}
      </button>
      {open &&
        typeof document !== 'undefined' &&
        createPortal(
          <span
            ref={tipRef}
            role="tooltip"
            id={id}
            className={'term-tip' + (pos?.below ? ' term-tip-below' : '')}
            style={
              pos
                ? ({
                    top: `${pos.top}px`,
                    left: `${pos.left}px`,
                    '--arrow-x': `${pos.arrowLeft}px`,
                    visibility: 'visible',
                  } as React.CSSProperties)
                : { top: '-9999px', left: '12px', visibility: 'hidden' }
            }
          >
            <strong>{term}</strong>
            <span>{definition}</span>
          </span>,
          document.body,
        )}
    </span>
  )
}

export function AnnotatedText({
  text,
  glossary,
  seen,
}: {
  text: string
  glossary?: Record<string, string>
  seen?: Set<string>
}) {
  if (!text) return null
  const merged: Record<string, string> = { ...DEFAULT_GLOSSARY, ...(glossary || {}) }
  const keys = Object.keys(merged)
    .filter((k) => k.trim().length >= 2)
    .sort((a, b) => b.length - a.length)
  if (!keys.length) return <>{text}</>

  const lookup = new Map<string, string>()
  for (const k of keys) lookup.set(k.toLowerCase(), merged[k])

  const pattern = new RegExp(`\\b(${keys.map(escapeRegExp).join('|')})\\b`, 'gi')
  const localSeen = seen || new Set<string>()
  const nodes: (string | React.ReactNode)[] = []
  let last = 0
  let match: RegExpExecArray | null

  while ((match = pattern.exec(text)) !== null) {
    const word = match[0]
    const norm = word.toLowerCase()
    const def = lookup.get(norm)
    if (!def || localSeen.has(norm)) continue
    localSeen.add(norm)
    if (match.index > last) nodes.push(text.slice(last, match.index))
    nodes.push(<Term key={`${match.index}-${norm}`} term={word} definition={def} />)
    last = match.index + word.length
  }
  if (last < text.length) nodes.push(text.slice(last))

  return <>{nodes}</>
}
