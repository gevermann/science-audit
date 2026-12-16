export function FeedSkeleton({ count = 5 }: { count?: number }) {
  return (
    <div className="skel-list" aria-busy="true" aria-label="Loading findings">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="record skel-record">
          <div className="min-w-0 flex-1">
            <div className="skel-row">
              <span className="skel skel-pill" style={{ width: '74px' }} />
              <span className="skel skel-pill" style={{ width: '132px' }} />
              <span className="skel skel-pill" style={{ width: '104px' }} />
            </div>
            <div className="skel skel-title" style={{ width: i % 2 === 0 ? '86%' : '74%' }} />
            <div className="skel skel-line" style={{ width: '96%' }} />
            <div className="skel skel-line" style={{ width: '68%' }} />
            <div className="skel-impact-bar">
              <span className="skel skel-pill" style={{ width: '68px' }} />
              <span className="skel skel-line" style={{ width: '55%', margin: 0 }} />
            </div>
            <div className="skel-row mt-3">
              <span className="skel skel-line-sm" style={{ width: '128px' }} />
              <span className="skel skel-line-sm" style={{ width: '48px' }} />
              <span className="skel skel-line-sm" style={{ width: '82px' }} />
            </div>
          </div>
        </div>
      ))}
    </div>
  )
}

export function FindingDetailSkeleton() {
  return (
    <div className="inner reading fd-stack" aria-busy="true" aria-label="Loading finding">
      <div className="skel skel-line-sm mb-8" style={{ width: '104px' }} />

      <section className="fd-card fd-hero-card">
        <div className="skel-row mb-3">
          <span className="skel skel-line-sm" style={{ width: '160px' }} />
          <span className="skel skel-line-sm" style={{ width: '46px' }} />
          <span className="skel skel-line-sm" style={{ width: '92px' }} />
          <span className="skel skel-line-sm" style={{ width: '96px' }} />
        </div>
        <div className="skel skel-h1" style={{ width: '94%' }} />
        <div className="skel skel-h1" style={{ width: '78%' }} />
        <div className="skel-issue-box">
          <div className="skel-row mb-3">
            <span className="skel skel-pill" style={{ width: '190px' }} />
            <span className="skel skel-pill" style={{ width: '112px' }} />
            <span className="skel skel-pill" style={{ width: '148px' }} />
          </div>
          <div className="skel skel-title" style={{ width: '88%' }} />
          <div className="skel skel-title" style={{ width: '54%', marginBottom: 0 }} />
        </div>
      </section>

      <section className="fd-card">
        <div className="skel skel-line-sm mb-2" style={{ width: '110px' }} />
        <div className="skel skel-title" style={{ width: '48%' }} />
        <div className="skel skel-line" style={{ width: '100%' }} />
        <div className="skel skel-line" style={{ width: '93%' }} />
        <div className="skel skel-line" style={{ width: '72%' }} />
      </section>

      <section className="fd-card">
        <div className="skel skel-line-sm mb-2" style={{ width: '140px' }} />
        <div className="skel skel-title" style={{ width: '64%' }} />
        <div className="skel skel-line" style={{ width: '98%' }} />
        <div className="skel skel-line" style={{ width: '85%' }} />
        <div className="skel-visual-box" />
      </section>
    </div>
  )
}

export function PaperDetailSkeleton() {
  return (
    <div className="inner reading" aria-busy="true" aria-label="Loading paper dossier">
      <div className="skel skel-line-sm mb-8" style={{ width: '104px' }} />
      <section className="paper">
        <div className="skel skel-line-sm mb-3" style={{ width: '104px' }} />
        <div className="skel skel-h1" style={{ width: '92%' }} />
        <div className="skel skel-h1" style={{ width: '66%' }} />
        <div className="skel skel-line mt-4" style={{ width: '78%' }} />
        <div className="skel-row mt-4">
          <span className="skel skel-line-sm" style={{ width: '140px' }} />
          <span className="skel skel-line-sm" style={{ width: '76px' }} />
          <span className="skel skel-line-sm" style={{ width: '94px' }} />
        </div>
      </section>
      <section className="fd-card influence-card mt-6">
        <div className="skel skel-line-sm mb-2" style={{ width: '148px' }} />
        <div className="skel skel-title" style={{ width: '44%' }} />
        <div className="skel skel-line" style={{ width: '88%' }} />
        <div className="skel-meters">
          {Array.from({ length: 4 }, (_, i) => (
            <div key={i} className="skel-meter-row">
              <span className="skel skel-line-sm" style={{ width: '110px' }} />
              <span className="skel skel-line-sm flex-1" />
            </div>
          ))}
        </div>
      </section>
      <div className="mt-8">
        <FeedSkeleton count={2} />
      </div>
    </div>
  )
}

export function ExploreSkeleton() {
  return (
    <div className="skel-explore" aria-busy="true" aria-label="Loading analytics">
      <section className="chart">
        <div className="skel skel-title" style={{ width: '42%' }} />
        <div className="skel skel-line" style={{ width: '78%' }} />
        <div className="skel-meters mt-5">
          {Array.from({ length: 5 }, (_, i) => (
            <div key={i} className="skel-meter-row">
              <span className="skel skel-pill" style={{ width: '72px' }} />
              <span className="skel skel-line-sm flex-1" />
              <span className="skel skel-line-sm" style={{ width: '68px' }} />
            </div>
          ))}
        </div>
      </section>
      <section className="chart">
        <div className="skel skel-title" style={{ width: '32%' }} />
        <div className="skel-meters mt-4">
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} className="skel-meter-row">
              <span className="skel skel-line-sm" style={{ width: '150px' }} />
              <span className="skel skel-line-sm flex-1" />
              <span className="skel skel-line-sm" style={{ width: '54px' }} />
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
