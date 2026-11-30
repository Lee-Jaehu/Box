// 한글 처리 — 서버(Node)와 브라우저가 같은 파일을 쓴다.
// 초성은 라이브러리 없이 유니코드 공식으로 직접 구한다:
//   음절 코드 = 0xAC00 + (초성 × 21 + 중성) × 28 + 종성  →  초성 = (코드 − 0xAC00) / 588
(function (root) {
  const CHO = ['ㄱ', 'ㄲ', 'ㄴ', 'ㄷ', 'ㄸ', 'ㄹ', 'ㅁ', 'ㅂ', 'ㅃ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅉ', 'ㅊ', 'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ'];
  const SYL_FIRST = 0xac00;
  const SYL_LAST = 0xd7a3;

  const isSyllable = (ch) => {
    const c = ch.codePointAt(0);
    return c >= SYL_FIRST && c <= SYL_LAST;
  };

  function chosung(word) {
    let out = '';
    for (const ch of word) {
      out += isSyllable(ch) ? CHO[Math.floor((ch.codePointAt(0) - SYL_FIRST) / 588)] : ch;
    }
    return out;
  }

  // 입력 한 줄 → 비교용 정규형.
  //  1) NFC: macOS 붙여넣기 등에서 오는 NFD(자모 분리형)를 완성형으로 합친다.
  //  2) 공백·문장부호·이모지·숫자·영문을 모두 지운다 ('사 과!' → '사과').
  //  3) 남은 글자가 완성형 음절이 아니면(낱자 'ㅅ', 조합 중 잔여물) 형식 오류로 본다.
  // 조사·어미는 따로 떼지 않는다. 초성 글자 수가 고정이라 '사과를'은 ㅅㄱ과
  // 글자 수부터 달라 자동으로 탈락한다.
  function normalize(raw) {
    const nfc = String(raw == null ? '' : raw).normalize('NFC');
    let word = '';
    let stray = false;
    for (const ch of nfc) {
      if (isSyllable(ch)) word += ch;
      else if (/[ᄀ-ᇿㄱ-ㆎꥠ-꥿ힰ-퟿]/.test(ch)) stray = true; // 낱자모
    }
    return { word, stray };
  }

  // 한 번에 여러 단어를 붙여넣거나 '사과, 수건'처럼 쓴 경우를 나눈다.
  // 공백은 단어 안 띄어쓰기('김치 찌개')일 수 있으므로 구분자로 쓰지 않는다.
  function splitEntries(raw) {
    return String(raw == null ? '' : raw)
      .split(/[,，、;\n\r\t/|]+/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  // 판정: 'ok' | 'empty' | 'jamo' | 'mismatch'
  // (사전 등재 여부는 서버에서만 본다. 브라우저에는 사전을 보내지 않는다.)
  function check(raw, pattern) {
    const { word, stray } = normalize(raw);
    if (!word) return { word, status: stray ? 'jamo' : 'empty' };
    if (stray) return { word, status: 'jamo' };
    if (chosung(word) !== pattern) return { word, status: 'mismatch' };
    return { word, status: 'ok' };
  }

  const api = { CHO, chosung, normalize, splitEntries, check, isSyllable };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Hangul = api;
})(typeof self !== 'undefined' ? self : this);
