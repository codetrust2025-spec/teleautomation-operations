function nameParts(name) {
  const tokens = String(name || '').normalize('NFKD').replace(/(\p{Script=Latin})\p{M}+/gu, '$1')
    .toLowerCase().match(/\p{L}[\p{L}\p{M}]*/gu) || []
  return { words: tokens.filter(token => token.length > 1), initials: tokens.filter(token => token.length === 1) }
}

function unmatched(left, right, matches = (a, b) => a === b) {
  const remaining = [...right]
  const unmatchedLeft = left.filter(value => {
    const index = remaining.findIndex(other => matches(value, other))
    if (index < 0) return true
    remaining.splice(index, 1)
    return false
  })
  return [unmatchedLeft, remaining]
}

// Only one inserted, dropped, repeated, transposed or mistyped letter.
function spellingDifference(a, b) {
  if (Math.min(a.length, b.length) < 5 || a[0] !== b[0]) return ''
  const first = a.split('').findIndex((char, index) => char !== b[index])
  const offset = first < 0 ? Math.min(a.length, b.length) : first
  if (a.length === b.length) {
    if (a[offset + 1] === b[offset] && a[offset] === b[offset + 1] && a.slice(offset + 2) === b.slice(offset + 2)) return 'transpose'
    return a.slice(offset + 1) === b.slice(offset + 1) ? 'substitute' : ''
  }
  const [short, long] = a.length < b.length ? [a, b] : [b, a]
  if (long.length !== short.length + 1 || long.slice(offset + 1) !== short.slice(offset)) return ''
  return long[offset] === long[offset - 1] || long[offset] === long[offset + 1] ? 'repeat' : 'insert'
}

function compareNames(invite, profile) {
  const [inviteWords, profileWords] = unmatched(invite.words, profile.words)
  const anchors = invite.words.length - inviteWords.length
  const hasLongAnchor = invite.words.some(word => word.length >= 4 && profile.words.includes(word))
  const [unmatchedInvite, profileInitials] = unmatched(inviteWords, profile.initials, (word, initial) => word[0] === initial)
  const [unmatchedProfile, inviteInitials] = unmatched(profileWords, invite.initials, (word, initial) => word[0] === initial)
  const [leftInitials, rightInitials] = unmatched(inviteInitials, profileInitials)
  if (leftInitials.length && rightInitials.length) return null

  if (!unmatchedInvite.length && !unmatchedProfile.length) {
    if (anchors >= 2) return { confident: true, reason: 'same_words' }
    // One full word plus an initial is useful for finding suggestions, but
    // does not distinguish people with the same surname and first initial.
    if (anchors && hasLongAnchor && invite.words.length + invite.initials.length >= 2
      && profile.words.length + profile.initials.length >= 2) return { confident: false }
  }
  if (anchors && hasLongAnchor && unmatchedInvite.length === 1 && unmatchedProfile.length === 1) {
    const variation = spellingDifference(unmatchedInvite[0], unmatchedProfile[0])
    if (variation) return { confident: variation === 'repeat' || variation === 'transpose', reason: 'spelling' }
  }
  return null
}

export function matchClientFromInvite(readName, candidates) {
  const invite = nameParts(readName)
  const matches = candidates.flatMap(candidate => {
    const result = compareNames(invite, nameParts(candidate.name))
    return result ? [{ candidate, ...result }] : []
  })
  // Consider competing near matches even when one result has the exact
  // spelling or word order. Never use roster order to break a tie.
  if (matches.length === 1 && matches[0].confident) {
    const { candidate, reason } = matches[0]
    return { name: candidate.name, candidate, reason, suggestions: [] }
  }
  const suggestions = matches.map(match => match.candidate)
  const reason = matches.length > 1 ? 'ambiguous' : invite.words.length === 1 ? 'one_word' : invite.words.length ? 'no_match' : 'none'
  return { name: '', reason, suggestions }
}
