const {test} = require('node:test');
const assert = require('node:assert/strict');
const {prepareFeed, matches, card, safeUrl, ago} = require('../jobs.js');
const now = 1798000000;
const job = {id:'abc123', t:'Fixture QA Engineer', c:'Fixture Company', l:'Anywhere', f:'Engineering',
  s:'Jobicy', u:'https://jobicy.com/jobs/fixture-qa', d:now-3600, expires_at:now+1000,
  r:true, lb:false, g:false, eligibility:'worldwide', tailor_ready:false, employment_type:'Full-Time'};
const feed = jobs => ({schema_version:1, status:'ok', updated:now-10, jobs});
test('unscanned and stale snapshots show no listings', () => {
  assert.equal(prepareFeed({schema_version:1,status:'not_scanned',updated:null,jobs:[]},now).status,'not_scanned');
  assert.equal(prepareFeed({...feed([job]),updated:now-2*86400},now).status,'stale');
  assert.equal(prepareFeed({...feed([job]),updated:now-2*86400},now).jobs.length,0);
});
test('invalid feed is rejected', () => {
  assert.throws(()=>prepareFeed({jobs:'not an array'},now));
  assert.throws(()=>prepareFeed({...feed([job]),updated:'<img>'},now));
});
test('only valid eligible, unexpired listings survive; dedup and sort', () => {
  const valid = {...job,id:'new',d:now-1};
  const items = prepareFeed(feed([job,job,valid,{...job,id:'expired',expires_at:now},
    {...job,id:'unknown',eligibility:'unclear'}, {...job,id:'bad',u:'javascript:alert(1)'},
    {...job,id:'future',d:now+1}, {...job,id:'too-long',expires_at:now+3*86400}, null]),now).jobs;
  assert.deepEqual(items.map(x=>x.id),['new','abc123']);
});
test('search, category, geography filters', () => {
  assert.equal(matches(job,{q:'qa company',field:'Engineering',where:'remote'}),true);
  assert.equal(matches(job,{q:'qa manager',field:'',where:'all'}),false);
  assert.equal(matches(job,{q:'',field:'Design',where:'all'}),false);
  assert.equal(matches(job,{q:'',field:'',where:'lb'}),false);
});
test('card escapes external text, credits source, no broken tailoring deeplink', () => {
  const html = card({...job,t:'<script>bad</script>',salary:'<img src=x>'},'HireBeee_bot',now);
  assert.match(html,/&lt;script&gt;/);
  assert.match(html,/&lt;img src=x&gt;/);
  assert.doesNotMatch(html,/<script>|<img|Tailor my CV/);
  assert.match(html,/Worldwide listed/);
  assert.match(html,/via .*Jobicy/);
  assert.match(html,/href="https:\/\/jobicy.com\/jobs\/fixture-qa"/);
});
test('explicit bot-linked listing retains its tailoring action', () => {
  assert.match(card({...job,tailor_ready:true},'HireBeee_bot',now),/start=job_abc123/);
});
test('URL and date checks', () => {
  assert.equal(safeUrl('https://user:pass@jobicy.com/jobs/1'),'');
  assert.equal(safeUrl('javascript:alert(1)'),'');
  assert.equal(safeUrl('https://jobicy.com\\evil.com'),'');
  assert.equal(ago(null,now),'date unavailable');
});
test('Himalayas card has separate original apply and attributed source links', () => {
  const html = card({...job, s:'Himalayas', u:'https://example.com/apply',
    source_url:'https://himalayas.app/companies/fixture/jobs/sample', eligibility:'lebanon'}, 'HireBeee_bot', now);
  assert.match(html,/href="https:\/\/example.com\/apply"/);
  assert.match(html,/href="https:\/\/himalayas.app\/companies\/fixture\/jobs\/sample"[^>]*>Himalayas/);
  assert.match(html,/Lebanon compatible \(source\)/);
});
