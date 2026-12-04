import test from 'node:test';
import assert from 'node:assert/strict';
import {filterOverview, overviewLabel, supplementalLeadInfo} from '../reader/overview.mjs';

const rows = [
  {id:'C0001',candidate_id:'C0001',title:'Dynamic Brain Causality',authors:['甲'],year:2026,venue:'ICML',categories:['A','E'],priority:'high',reading_status:'candidate',publication_status:'unverified',bibliography_status:'pending',fulltext_status:'pending',relevance:'脑网络时变结构'},
  {id:'P0001',paper_id:'P0001',title:'Neural Granger',authors:['Tank'],year:2022,venue:'IEEE',categories:['B'],priority:'medium',reading_status:'deep_read',publication_status:'published',bibliography_status:'verified',fulltext_status:'available'},
  {id:'C0002',candidate_id:'C0002',title:'Benchmark',authors:['乙'],year:2025,venue:'ICML',categories:['D'],priority:'high',reading_status:'candidate',publication_status:'accepted',bibliography_status:'pending',fulltext_status:'pending'}
];

test('combines registration, topic, source and year filters without changing input',()=>{
  const before=JSON.stringify(rows);
  assert.deepEqual(filterOverview(rows,{registration:'candidate',category:'A',venue:'ICML',year:'2026'}).map(row=>row.id),['C0001']);
  assert.equal(JSON.stringify(rows),before);
});
test('keeps publication, bibliography and reading filters independent',()=>{
  assert.deepEqual(filterOverview(rows,{publication_status:'published'}).map(row=>row.id),['P0001']);
  assert.deepEqual(filterOverview(rows,{bibliography_status:'pending',reading_status:'deep_read'}),[]);
  assert.deepEqual(filterOverview(rows,{fulltext_status:'pending',priority:'high'}).map(row=>row.id),['C0001','C0002']);
});
test('search covers authors, relevance and Chinese category names',()=>{
  assert.deepEqual(filterOverview(rows,{query:' tank '}).map(row=>row.id),['P0001']);
  assert.deepEqual(filterOverview(rows,{query:'脑网络时变'}).map(row=>row.id),['C0001']);
  assert.deepEqual(filterOverview(rows,{query:'评测'}).map(row=>row.id),['C0002']);
});
test('sorts stable by priority then descending year and supports title/year order',()=>{
  assert.deepEqual(filterOverview(rows).map(row=>row.id),['C0001','C0002','P0001']);
  assert.deepEqual(filterOverview(rows,{sort:'title'}).map(row=>row.id),['C0002','C0001','P0001']);
  assert.deepEqual(filterOverview([...rows,{id:'C0003',title:'Unknown',priority:null,year:null}],{sort:'year'}).map(row=>row.id),['C0001','C0002','P0001','C0003']);
});
test('unknown values remain visible and missing values do not imply verification',()=>{
  assert.equal(overviewLabel('publication',''), '待确认');
  assert.equal(overviewLabel('bibliography','unverified'), '待核书目');
  assert.equal(overviewLabel('publication','future_status'),'future_status');
});
test('supplemental leads list missing facts without changing the main candidate table',()=>{
  const info = supplementalLeadInfo({title:'Arrow',venue:'ICML',authors:[],year:null,publication_status:'unverified'});
  assert.equal(info.title,'Arrow');
  assert.deepEqual(info.missing,['年份','作者','官方入口','正式出版信息']);
  assert.equal(info.description,'待补查：年份、作者、官方入口、正式出版信息');
  assert.equal(filterOverview(rows).length,3);
  assert.equal(supplementalLeadInfo({}).title,'题名待补');
  assert.deepEqual(supplementalLeadInfo({title:'Known',year:2025,authors:['A'],venue:'ICML',source_url:'https://example.org',publication_status:'published'}).missing,[]);
});
test('Zotero export states have Chinese labels without implying a completed export',()=>{
  const states = {needs_link:'待关联论文',needs_authorization:'待授权',unavailable:'Zotero 当前不可用',bridge_required:'需要本地连接组件',denied:'写入未获授权',partial:'部分完成',validation_failed:'笔记检查未通过',stale:'需要重新核对关联',busy:'正在处理',ready:'可以连接',authorized:'已获写入授权'};
  for(const [value,label] of Object.entries(states)) assert.equal(overviewLabel('sync',value),label);
});
