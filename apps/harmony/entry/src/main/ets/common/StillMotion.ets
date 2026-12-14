/** Same spacing as ActorDetailPage on the web. Signed URLs are opaque. */
export function spacedStillMotion(urls: string[], workKeys: string[]): string[] {
  const result: string[] = [];
  let first: number = -1;
  for (let i = 0; i < urls.length; i++) {
    result.push('');
    if (urls[i].length > 0 && first <= 0) {
      first = i;
    }
  }
  if (first < 0) {
    return result;
  }
  result[first] = urls[first];
  if (urls.length < 4) {
    return result;
  }
  for (let gap = 3; gap >= 2; gap--) {
    for (let i = first + gap; i < urls.length; i++) {
      if (urls[i].length > 0 && urls[i] !== urls[first] && workKeys[i] !== workKeys[first]) {
        result[i] = urls[i];
        return result;
      }
    }
  }
  if (first >= 2 && urls[0] !== urls[first] && workKeys[0] !== workKeys[first]) {
    result[0] = urls[0];
  }
  return result;
}
