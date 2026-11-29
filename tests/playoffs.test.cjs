const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
const source = html.split('<script>')[1].split('const scoreOK =')[0];
const context = vm.createContext({});
vm.runInContext(source, context);
const run = expression => vm.runInContext(expression, context);
const call = (expression, vars) => {
  Object.assign(context, vars);
  return JSON.parse(JSON.stringify(run(expression)));
};
const normalInput = "({teams:T,games:G,picks:G.map(()=>-1),scores:G.map(()=>null),mode:'exact',team:7})";

test('independent binary enumeration matches every baseline seed count', () => {
  const result = call(`calculate(${normalInput})`);
  const {teams,games} = call('({teams:T,games:G})');
  const expected = teams.map(() => Array(teams.length).fill(0));
  function enumerate(i, wins) {
    if (i === games.length) {
      for (const [j, team] of teams.entries()) {
        const rank = teams.filter((opponent,k) =>
          wins[k] > wins[j] || (wins[k] === wins[j] && opponent.pf > team.pf)).length;
        expected[j][rank]++;
      }
      return;
    }
    for (const team of [games[i].a, games[i].b]) {
      wins[team]++;
      enumerate(i+1, wins);
      wins[team]--;
    }
  }
  enumerate(0, teams.map(t => t.w));
  assert.equal(result.count, 32768);
  assert.deepEqual(result.seed, expected);
  assert.equal(result.play.reduce((a,b) => a+b,0), 6*result.count);
  assert.equal(result.bye.reduce((a,b) => a+b,0), 2*result.count);
});

test('Team Jim is alive when an unlocked tie can change the cutoff', () => {
  const input = call(normalInput);
  input.picks = [...'ATH?AAAAAATHATH'].map(p => 'HAT'.indexOf(p));
  const result = call('calculate(input)', {input});
  assert.equal(result.statuses[6], 'Alive');
  assert.equal(result.play[6], 0, 'the equal-weight binary model still excludes that tie');
  input.picks[3] = 2;
  assert.equal(call('calculate(input)', {input}).play[6], 1);
});

test('an unresolved PF cutoff retains a qualifying range across a one-cent boundary', () => {
  const input = call(normalInput);
  input.picks.fill(0);
  input.picks[6] = 1;
  for (const [points, expected] of [[66.07,[0,0]], [66.08,[0,1]], [66.09,[1,1]]]) {
    input.scores[3] = [points,65.08];
    const {play,playMax} = call('calculate(input)', {input});
    assert.deepEqual([play[7],playMax[7]], expected);
  }
});

test('a locked rare upset preserves score variation and the selected result', () => {
  const scores = call(`(() => {
    const model = {floor:[0,0],mean:[80,160],spread:[12,12]};
    const locked = lockModel(model,0), rng = sampler();
    return Array.from({length:5000},() => sampleScore(model,0,rng,locked));
  })()`);
  const margins = scores.map(([a,b]) => a-b);
  assert(margins.every(x => x > 0));
  assert(margins.filter(x => x === 1).length < 100);
  const average = margins.reduce((a,b) => a+b,0) / margins.length;
  assert(average > 300 && average < 380);
});

test('live points move the score floor, remaining spread and win likelihood', () => {
  const initial = call('gameModel({a:0,b:1},{scores:[0,0],projected:[130,120]},[120,120],24)');
  const live = call('gameModel({a:0,b:1},{scores:[130,119],projected:[130,120]},[120,120],24)');
  assert(live.spread.every((sd,i) => sd < initial.spread[i]));
  function samples(model) {
    return call(`(() => { const rng = sampler();
      return Array.from({length:5000}, () => sampleScore(model,-1,rng)); })()`, {model});
  }
  const later = samples(live);
  assert(later.every(([a,b]) => a >= 13000 && b >= 11900));
  assert(later.filter(([a,b]) => a > b).length > samples(initial).filter(([a,b]) => a > b).length);
});

function enumerateRecords(teams, games, base, visit) {
    const picks = base.slice();
    function search(i) {
        if (i === games.length) {
            const wins = teams.map(t => 2*t.w);
            games.forEach(({a,b}, j) => {
                const [home,away] = [[2,0],[0,2],[1,1]][picks[j]];
                wins[a] += home;
                wins[b] += away;
            });
            visit(picks, wins);
        } else if (base[i] < 0) {
            for (const pick of [0,1,2]) { picks[i] = pick; search(i+1); }
        } else {
            search(i+1);
        }
    }
    search(0);
}

test('qualification checklist agrees with ternary enumeration on each available own path', () => {
  const {teams,games} = call('({teams:T,games:G})');
  const fixtures = [
    {team:6, picks:[...'ATH?AAAAAATHATH'].map(x => 'HAT'.indexOf(x))},
    {team:7, picks:[...'ATH?AAH??AA?A?H'].map(x => 'HAT'.indexOf(x))},
    {team:8, picks:[...'THAA?HAH?A?H??H'].map(x => 'HAT'.indexOf(x))}
  ];
  for (const {team,picks} of fixtures) {
    const own = games.flatMap(({a,b},i) => picks[i] < 0 && (a === team || b === team) ? [i] : []);
    const expected = new Map();
    enumerateRecords(teams,games,picks,(outcomes,wins) => {
      const key = JSON.stringify(own.map(i => [i,outcomes[i]]));
      const entry = expected.get(key) ?? {always:true, possible:false, clear:false};
      const opponents = wins.filter((_,i) => i !== team);
      const clear = opponents.filter(w => w >= wins[team]).length < 6;
      entry.always &&= clear;
      entry.clear ||= clear;
      entry.possible ||= opponents.filter(w => w > wins[team]).length < 6;
      expected.set(key,entry);
    });
    const routes = call('qualificationRoutes(teams,games,picks,team)', {teams,games,picks,team});
    const actual = Object.fromEntries(routes.map(route => [JSON.stringify(route.own),route.kind]));
    assert.deepEqual(actual,Object.fromEntries([...expected]
      .filter(([,state]) => state.possible)
      .map(([key,state]) => [key,state.always ? 'record' : state.clear ? 'help' : 'pf'])));
  }
});

test('suggested help guarantees a berth even when every unpicked game can tie', () => {
  const {teams,games} = call('({teams:T,games:G})');
  const picks = games.map(() => -1), team = 7;
  const [route] = call('qualificationRoutes(teams,games,picks,team)', {teams,games,picks,team});
  assert.equal(route.kind, 'help');
  assert(route.help.length > 0);
  for (const [i,pick] of [...route.own,...route.help]) picks[i] = pick;
  enumerateRecords(teams,games,picks,(_,wins) => {
    assert(wins.filter((w,i) => i !== team && w >= wins[team]).length < 6);
  });
});

test('cut-line snapshot counts only complete current scores and official finals', () => {
  const {teams,games} = call('({teams:T,games:G})');
  const official = games.map(() => null);
  official[0] = [99,101];
  const feed = {currentWeek:13, games:games.map(() => ({scores:[null,null]}))};
  for (const [i,scores] of [[1,[150,75]], [5,[0,0]], [6,[80,null]], [7,[75,125]], [10,[50,25]]]) {
    feed.games[i].scores = scores;
  }
  const current = call('cutLineSnapshot(teams,games,official,feed,true)', {teams,games,official,feed});
  const completed = call('cutLineSnapshot(teams,games,official,feed,false)');
  assert.equal(current.liveCount,1);
  assert.equal(completed.liveCount,0);
  assert.equal(current.standings.records[7], '5–7');
  assert.equal(current.standings.pf[7], 139872);
  assert.equal(current.standings.first[7], 5);
  assert.equal(completed.standings.records[7], '4–7');
  assert.equal(completed.standings.pf[3], 124886);
  assert.equal(completed.standings.pf[2], 144080);
});

test('cut line keeps both sides of an unresolved sixth-seed tie', () => {
  const {teams,games} = call('({teams:T,games:G})');
  teams[6].w = teams[5].w;
  teams[6].pf = teams[5].pf;
  const result = call('cutLineData(cutLineSnapshot(teams,games,official,null,false).standings,6)',
    {teams,games,official:games.map(() => null)});
  assert.equal(result.position[5],'tie');
  assert.equal(result.position[6],'tie');
  assert.equal(result.gap,0);
  assert.equal(result.rival,5);
  assert(result.rows.includes(5) && result.rows.includes(6));
  assert.equal(result.tied,true);
  teams[6].pf += .01;
  const separated = call('cutLineData(cutLineSnapshot(teams,games,official,null,false).standings,6)',{teams});
  assert.equal(separated.position[6],'in');
  assert.equal(separated.position[5],'out');
  assert.equal(separated.gap,1);
});

test('pick deltas compare shares and leave overlapping PF ranges unsigned', () => {
  assert.deepEqual(call('pickDelta([1,1,4],[4,4,10],1)'), {direction:'up',text:'+15.0'});
  assert.deepEqual(call('pickDelta([6,6,10],[1,1,4],1)'), {direction:'down',text:'−35.0'});
  assert.deepEqual(call('pickDelta([1,2,10],[4,5,10],1)'), {direction:'up',text:'+20.0 to +40.0'});
  assert.equal(call('pickDelta([2,4,10],[3,5,10],1)'), null);
  assert.equal(call('pickDelta([25,25,100],[251,251,1000],0)'), null);
});

test('this-week lines are sufficient with ties allowed and as short as possible', () => {
  const {teams,games} = call('({teams:T,games:G})');
  const status = picks => run(`recordStatus(T,G,${JSON.stringify(picks)},${context.team})`);
  const states = [
    {week:12, picks:games.map(() => -1)},
    {week:13, picks:games.map(g => g.w === 12 ? 0 : -1)},
    {week:14, picks:games.map(g => g.w < 14 ? 1 : -1)},
  ];
  let checked = 0;
  for (const {week,picks} of states) {
    const open = games.flatMap((g,i) => g.w === week && picks[i] < 0 ? [i] : []);
    for (let team = 0; team < teams.length; team++) {
      context.team = team;
      const lines = call(`weekLines(T,G,${JSON.stringify(picks)},${team},${week})`);
      for (const [target, fixed] of [['Clinched', lines.clinch], ['Eliminated', lines.eliminate]]) {
        // Does every completion of the week, ties included, reach the target?
        const settles = assignment => {
          const free = open.filter(i => !assignment.some(([j]) => j === i));
          for (let code = 0; code < 3 ** free.length; code++) {
            const scenario = picks.slice();
            for (const [i,pick] of assignment) scenario[i] = pick;
            free.forEach((i,j) => { scenario[i] = Math.floor(code / 3 ** j) % 3; });
            if (status(scenario) !== target) return false;
          }
          return true;
        };
        const shorter = size => {
          const pick = (from, chosen) => chosen.length === size
            ? Array.from({length:2 ** size}, (_,bits) => chosen.map((i,t) => [i,(bits >> t) & 1])).some(settles)
            : open.slice(from).some((i,j) => pick(from + j + 1, [...chosen, i]));
          return pick(0, []);
        };
        if (fixed) {
          assert.ok(settles(fixed), `${target} line for team ${team} in week ${week}`);
          for (let size = 1; size < fixed.length; size++) assert.ok(!shorter(size));
          checked++;
        } else {
          for (let size = 1; size <= open.length; size++) assert.ok(!shorter(size), `missed ${target} for ${team}`);
        }
      }
    }
  }
  assert.ok(checked > 0);
});

test('a summary run for the live line counts the same outcomes as a full run', () => {
  const live = "({teams:T,games:G,picks:G.map((g,i)=>i===7?1:-1),scores:G.map((g,i)=>i===7?[75.5,101.25]:null),mode:'exact',team:7})";
  const full = call(`calculate(${live})`);
  const summary = call(`calculate(Object.assign(${live},{summary:true}))`);
  for (const key of ['play','playMax','bye','byeMax','seed','seedMax','count']) assert.deepEqual(summary[key], full[key], key);
  assert.deepEqual(summary.routes, []);
  assert.equal(summary.week, null);
});

test('per-team impact counts agree with the selected team and seat six teams', () => {
  const result = call(`calculate(${normalInput})`);
  for (const i of result.free) {
    for (const side of [0, 1]) {
      const counts = result.teamImpact[i][side], [total, lo, hi] = result.impact[i][side];
      assert.deepEqual(counts[7], [lo, hi]);
      const sure = counts.reduce((sum, [inPlay]) => sum + inPlay, 0);
      const possible = counts.reduce((sum, [, maybe]) => sum + maybe, 0);
      assert.ok(sure <= 6 * total && 6 * total <= possible, `game ${i} side ${side}`);
    }
  }
});
