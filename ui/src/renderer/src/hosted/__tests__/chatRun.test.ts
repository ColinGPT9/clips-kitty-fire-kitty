// env: {"VITE_HOSTED": "1"}
/** Starting a run from AI Chat (hosted/chatRun.ts): the focus taken from the
 *  typed request, the dock-to-page hand-over, and the status lines written
 *  into the conversation in place. */
import assert from 'node:assert/strict'
import { chatState, resetChat } from '../../lib/assistantChat'
import {
  focusFromRequest,
  madeLine,
  onChatRun,
  requestChatRun,
  runStatusLines,
  sayRunStatus,
  uploadLine,
  type ChatRunRequest
} from '../chatRun'
import { run, test } from './harness'

test('chat run: "Clip this video" alone means no focus', () => {
  for (const text of ['Clip this video', 'clip this video.', '  Clip this video!  ', 'Clip my video', 'Clip this', '']) {
    assert.equal(focusFromRequest(text), '', text)
  }
})

test('chat run: the words after "Clip this video" are the focus', () => {
  assert.equal(focusFromRequest('Clip this video, the robberies'), 'the robberies')
  assert.equal(focusFromRequest('Clip this video about the car chases'), 'the car chases')
  assert.equal(focusFromRequest('clip this video: funniest moments.'), 'funniest moments')
  assert.equal(focusFromRequest('Make Shorts from this video about the heist'), 'the heist')
  assert.equal(focusFromRequest('Please clip this video, focus on the police chase'), 'the police chase')
})

test('chat run: other words are the focus as they are, at most 300 characters', () => {
  assert.equal(focusFromRequest('the robberies'), 'the robberies')
  assert.equal(focusFromRequest('x'.repeat(400)).length, 300)
})

test('chat run: the last line says how many Shorts from how long a video, no list', () => {
  assert.equal(madeLine(4, 12.4), 'Made 4 Shorts from a 12-minute video.')
  assert.equal(madeLine(0, 3), 'Made 0 Shorts from a 3-minute video.')
  assert.equal(madeLine(1, 0.2), 'Made 1 Short from a 1-minute video.')
  assert.match(madeLine(7, 9.6), /^Made \d+ Shorts? from a \d+-minute video\.$/)
})

test('chat run: the upload line shows the percent', () => {
  assert.equal(uploadLine('gta.mp4', 0.423), 'Uploading gta.mp4… 42%')
  assert.equal(uploadLine('gta.mp4', 2), 'Uploading gta.mp4… 100%')
})

test('chat run: the dock hands the file to the page, only while the page takes it', () => {
  const file = { name: 'gta.mp4' } as File
  assert.equal(requestChatRun({ file, text: 'Clip this video' }), false)
  const got: ChatRunRequest[] = []
  const off = onChatRun((req) => got.push(req))
  assert.equal(requestChatRun({ file, text: 'Clip this video, the robberies' }), true)
  assert.equal(got.length, 1)
  assert.equal(got[0].file, file)
  assert.equal(got[0].text, 'Clip this video, the robberies')
  off()
  assert.equal(requestChatRun({ file, text: 'again' }), false)
})

test('chat run: a status line is written again in place under its id', () => {
  resetChat()
  sayRunStatus('upload-1', uploadLine('gta.mp4', 0))
  sayRunStatus('upload-1', uploadLine('gta.mp4', 0.5))
  sayRunStatus('upload-1', 'Uploaded gta.mp4.')
  sayRunStatus('run-1', 'The run started.')
  sayRunStatus('done-1', madeLine(3, 10))
  assert.deepEqual(runStatusLines(), ['Uploaded gta.mp4.', 'The run started.', 'Made 3 Shorts from a 10-minute video.'])
  const turns = chatState().turns
  assert.equal(turns.length, 3)
  assert.ok(turns.every((turn) => turn.role === 'assistant' && turn.runStatus))
  resetChat()
})

void run()
