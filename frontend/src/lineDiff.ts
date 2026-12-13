export interface DiffLine {
  kind: "same" | "removed" | "added";
  text: string;
}

function prefixLengths(left: string[], right: string[]) {
  const lengths = new Uint32Array(right.length + 1);
  for (const line of left) {
    let diagonal = 0;
    for (let j = 1; j <= right.length; j++) {
      const previous = lengths[j];
      lengths[j] = line === right[j - 1] ? diagonal + 1 : Math.max(previous, lengths[j - 1]);
      diagonal = previous;
    }
  }
  return lengths;
}

// 將 A 切成兩半，用前綴和後綴的長度找出 B 的最佳切點。
function splitPoint(first: string[], last: string[], right: string[]) {
  const prefix = prefixLengths(first, right);
  const suffix = prefixLengths([...last].reverse(), [...right].reverse());
  let split = 0;
  for (let j = 1; j <= right.length; j++) {
    if (prefix[j] + suffix[right.length - j] > prefix[split] + suffix[right.length - split]) split = j;
  }
  return split;
}

function collectCommon(left: string[], right: string[], common: string[]) {
  if (!left.length || !right.length) return;
  if (left.length === 1) {
    if (right.includes(left[0])) common.push(left[0]);
    return;
  }
  const middle = Math.floor(left.length / 2);
  const first = left.slice(0, middle);
  const last = left.slice(middle);
  const split = splitPoint(first, last, right);
  collectCommon(first, right.slice(0, split), common);
  collectCommon(last, right.slice(split), common);
}

export function lineDiff(a: string, b: string): DiffLine[] {
  const left = a === "" ? [] : a.split(/\r?\n/);
  const right = b === "" ? [] : b.split(/\r?\n/);
  const common: string[] = [];
  let start = 0;
  while (start < left.length && start < right.length && left[start] === right[start]) {
    common.push(left[start]);
    start++;
  }
  let end = 0;
  while (end < left.length - start && end < right.length - start && left[left.length - 1 - end] === right[right.length - 1 - end]) end++;
  collectCommon(left.slice(start, left.length - end), right.slice(start, right.length - end), common);
  for (let i = left.length - end; i < left.length; i++) common.push(left[i]);

  const diff: DiffLine[] = [];
  let i = 0;
  let j = 0;
  for (const text of common) {
    while (left[i] !== text) diff.push({ kind: "removed", text: left[i++] });
    while (right[j] !== text) diff.push({ kind: "added", text: right[j++] });
    diff.push({ kind: "same", text });
    i++;
    j++;
  }
  while (i < left.length) diff.push({ kind: "removed", text: left[i++] });
  while (j < right.length) diff.push({ kind: "added", text: right[j++] });
  return diff;
}
