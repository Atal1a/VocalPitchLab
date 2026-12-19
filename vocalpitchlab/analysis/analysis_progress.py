"""Report completed model chunks without changing their boundaries or order."""
from math import ceil
from time import monotonic


class SegmentProgress:
    def __init__(self, start, end, emit):
        self.start = start
        self.end = end
        self.emit = emit
        self.percent = start

    def update(self, done, total):
        now = monotonic()
        if done == 1:
            # The first chunk can include one-time model setup.
            self.first_done = now
        if 0 < done < total and now - self.last_sent < 0.5:
            return
        self.last_sent = now
        eta = -1
        if 3 <= done < total and now - self.first_done >= 1.5:
            eta = ceil((total - done) * (now - self.first_done) / (done - 1))
        if total:
            percent = self.start + (self.end - self.start) * done // total
            # Retried attempts can use smaller chunks. Keep the overall bar steady.
            self.percent = max(self.percent, min(percent, self.end - 1))
        self.emit(progress=self.percent, segmentDone=done, segmentTotal=total, segmentEta=eta)

    def iterate(self, chunks):
        total = len(chunks)
        self.update(0, total)
        for done, chunk in enumerate(chunks, 1):
            yield chunk
            self.update(done, total)
