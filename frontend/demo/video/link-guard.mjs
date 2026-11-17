// Storyboard text must not name a URL or host until a publication URL is chosen and verified:
// the existing public demo does not serve the Phase 8A workflow shown in the video frames.
// Matches schemes, www., localhost, IPv4 addresses and dotted host names ending in letters
// (so version numbers such as v2.4.0 and figures such as 24.8 do not match).
export const NAMED_LINK = /[a-z][a-z0-9+.-]*:\/\/|\bwww\.|\blocalhost\b|\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b/i;

export const STORYBOARD_TEXT_FIELDS = ['section', 'title', 'body', 'callout', 'caption', 'source', 'narration'];

// Every rendered string: the disclosure shown on each card, plus each scene's text fields.
export function linkFindings(storyboard) {
  const found = [];
  if (NAMED_LINK.test(String(storyboard.disclosure ?? ''))) found.push('disclosure');
  for (const [index, scene] of (storyboard.scenes ?? []).entries()) {
    for (const field of STORYBOARD_TEXT_FIELDS) {
      if (NAMED_LINK.test(String(scene[field] ?? ''))) found.push(`scene ${index + 1} ${field}`);
    }
  }
  return found;
}
