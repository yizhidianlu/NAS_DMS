import test from 'node:test'
import assert from 'node:assert/strict'
import { mediaSource, mediaKey } from '../src/mediaSource.js'
test('same reused file ID on another case cannot share playback or poster URL',()=>{
 const item={id:1,sha256:'a'.repeat(64),media_url:'/media/old.mp4'}
 for(const kind of ['file','thumbnail','verify']) assert.notEqual(mediaSource(1,item,kind),mediaSource(2,item,kind))
 assert.notEqual(mediaKey(1,item),mediaKey(2,item))
})
test('same case and file ID with replaced content creates a fresh player and URLs',()=>{
 const a={id:1,sha256:'a'.repeat(64)},b={...a,sha256:'b'.repeat(64)}
 assert.notEqual(mediaKey(1,a),mediaKey(1,b))
 for(const kind of ['file','thumbnail']) assert.notEqual(mediaSource(1,a,kind),mediaSource(1,b,kind))
})
test('play and download use the same identity and ignore stale filename based URL',()=>{
 const item={id:7,sha256:'a'.repeat(64),media_url:'/media/wrong.mp4'}
 const u=new URL('http://local'+mediaSource(3,item))
 assert.equal(u.pathname,'/api/videos/7/file');assert.equal(u.searchParams.get('case_id'),'3')
 assert.equal(u.searchParams.get('sha256'),item.sha256)
})
