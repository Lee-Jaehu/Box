// 채점 — 순수 함수. 소켓·시간과 무관해서 고정 테스트로 검증한다.
//
// 규칙 (Boggle 방식):
//  - 한 사람이 같은 단어를 여러 번 내도 한 번으로 친다.
//  - 사회자가 '같은 단어'로 묶은 단어(merges: 별칭 → 대표)는 대표 단어로 바꿔 센다.
//  - 인정된 단어 중 그 단어를 낸 사람이 정확히 1명이면 그 사람 1점, 2명 이상이면 모두 0점.
//  - 인정되지 않은 단어(사전 미등재로 기각, 사회자 기각)는 0점이고, 겹침 계산에도 넣지 않는다.
//    예) A·B가 모두 '사귀'를 냈는데 기각됐다면 아무 영향 없음.
//
// 입력
//   entries:   { [playerId]: string[] }   이미 정규화·초성 검사를 통과한 단어들
//   verdict:   (word) => boolean          최종 인정 여부 (사전 + 사회자 결정 반영)
//   merges:    { [alias]: canonical }     사회자가 묶은 단어
// 출력
//   { perPlayer: { [playerId]: { score, words: [{ word, canonical, status }] } },
//     byWord: { [canonical]: { players: [...], accepted } } }
//   status: 'unique' (1점) | 'dup' (겹침 0점) | 'rejected' (불인정 0점)

function resolve(word, merges) {
  // 묶음이 사슬(A→B→C)이어도 끝까지 따라간다.
  // 순환(A→B→A)은 게임에서 막지만, 생기더라도 순환 안의 모든 단어가
  // 같은 대표(가나다순 첫 단어)로 모이도록 결정적으로 처리한다.
  const has = (w) => merges && Object.prototype.hasOwnProperty.call(merges, w);
  const path = [];
  let w = word;
  while (has(w)) {
    const i = path.indexOf(w);
    if (i >= 0) return path.slice(i).sort()[0];
    path.push(w);
    w = merges[w];
  }
  return w;
}

function score(entries, verdict, merges = {}) {
  const byWord = {};
  const perPlayer = {};

  for (const [pid, words] of Object.entries(entries)) {
    const mine = new Set();
    perPlayer[pid] = { score: 0, words: [] };
    for (const word of words) {
      const canonical = resolve(word, merges);
      if (mine.has(canonical)) continue; // 같은 사람 중복은 무시
      mine.add(canonical);
      perPlayer[pid].words.push({ word, canonical });
      if (!byWord[canonical]) byWord[canonical] = { players: [], accepted: false };
      byWord[canonical].players.push(pid);
    }
  }

  for (const [canonical, info] of Object.entries(byWord)) {
    // 묶음은 대표 단어의 판정을 따른다 (워크샵→워크숍으로 묶으면 워크숍 기준)
    info.accepted = verdict(canonical);
  }

  for (const p of Object.values(perPlayer)) {
    for (const w of p.words) {
      const info = byWord[w.canonical];
      if (!info.accepted) w.status = 'rejected';
      else if (info.players.length === 1) w.status = 'unique';
      else w.status = 'dup';
      if (w.status === 'unique') p.score += 1;
    }
  }

  return { perPlayer, byWord };
}

// 예측 베팅 정산.
//   bet = 0      → 보너스 없음
//   base ≥ bet   → +bet (예측 성공)
//   base < bet   → −bet (예측 실패)
// base는 이번 라운드에 '나만 쓴 단어' 수(= 베팅 전 점수).
function settleBet(base, bet) {
  if (!bet) return 0;
  return base >= bet ? bet : -bet;
}

module.exports = { score, resolve, settleBet };
