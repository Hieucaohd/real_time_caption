"""Read a growing, revisable composer without appending its whole text repeatedly."""
import re
from difflib import SequenceMatcher


# Bound the quadratic diff even when a long recording is revised on every poll.
REVISION_WINDOW = 320
END_PUNCTUATION = '.!?,;:…。！？、，；：'
TOKEN = re.compile(r'(?:(?![\u3040-\u30ff\u3400-\u9fff])\w)+|\S')


def normalized(text):
    return re.sub(r'\s+', ' ', text or '').strip()


class DictationText:
    def __init__(self, baseline='', *, stable_seconds=.8, idle_seconds=1.5):
        self.text = normalized(baseline)
        self.offset = len(self.text)
        self.changed_at = 0.0
        self.candidate = ''
        self.candidate_since = 0.0
        self.stable_seconds, self.idle_seconds = stable_seconds, idle_seconds

    def _move_boundary(self, text):
        if not self.offset or text.startswith(self.text[:self.offset]):
            return self.offset
        # A final period is often replaced with a comma and additional speech.
        # Matching that period to the end of the NEW sentence would discard it.
        committed = self.text[:self.offset].rstrip(END_PUNCTUATION)
        if not committed:
            return 0
        boundary = len(committed)
        if not text.startswith(committed):
            start = max(0, boundary - REVISION_WINDOW)
            new_start = start
            if start and not text.startswith(committed[:start]):
                # Earlier edits can shift the window. Prefer the nearest copy
                # of the anchor so repeated phrases remain distinct.
                anchor = committed[start:start + 48]
                matches = (text.rfind(anchor, 0, start + len(anchor)), text.find(anchor, start))
                new_start = min((i for i in matches if i >= 0), key=lambda i: abs(i - start), default=start)
            # Match words instead of individual letters from unrelated words.
            # Keep CJK characters separate for speech without spaces.
            old = TOKEN.findall(committed[start:].casefold())
            new = list(TOKEN.finditer(text, new_start, new_start + 2 * REVISION_WINDOW))
            matcher = SequenceMatcher(None, old, [m.group().casefold() for m in new], autojunk=False)
            blocks = matcher.get_matching_blocks()
            if sum(block.size for block in blocks) < len(old) * .5:
                return 0
            # The final block is a sentinel. Allow a correction of the last
            # word without swallowing all the new speech that follows it.
            last = blocks[-2]
            count = min(len(new), last.b + len(old) - last.a)
            boundary = new[count - 1].end()
        while boundary < len(text) and text[boundary] in END_PUNCTUATION:
            boundary += 1
        return boundary

    def update(self, text, now, *, flush=False):
        text = normalized(text)
        # Ignore transient empty snapshots while the editor is hydrating.
        if text and text != self.text:
            self.offset = self._move_boundary(text)
            self.text, self.changed_at = text, now
        tail = self.text[self.offset:]
        pending = tail.lstrip()
        candidate = ''
        if flush or now - self.changed_at >= self.idle_seconds:
            candidate = pending
        elif self.candidate and pending.startswith(self.candidate):
            candidate = self.candidate
        else:
            endings = list(re.finditer(r'[。！？]|[.!?](?=\s|$)', pending))
            if endings:
                candidate = pending[:endings[-1].end()]
            elif len(pending) > 180:
                # Long unpunctuated speech reaches the DB; keep the newest words
                # revisable in the preview instead of stopping the microphone.
                cut = pending.rfind(' ', 0, 160)
                if cut > 0:
                    candidate = pending[:cut]
        if candidate != self.candidate:
            self.candidate, self.candidate_since = candidate, now
        ready = flush or now - self.changed_at >= self.idle_seconds or now - self.candidate_since >= self.stable_seconds
        if candidate and ready:
            self.offset += len(tail) - len(pending) + len(candidate)
            self.candidate = ''
            return [candidate], self.text[self.offset:].lstrip()
        return [], pending
