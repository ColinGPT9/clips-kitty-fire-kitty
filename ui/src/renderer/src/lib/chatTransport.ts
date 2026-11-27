/** Where the AI Chat panel's three calls go.
 *
 *  Desktop: the engine's /agent/status, /agent/models and /agent/chat,
 *  exactly as before (api.agentStatus, api.agentModels, api.agentChat).
 *
 *  Clips Kitty Fire Kitty, the hosted page (VITE_HOSTED='1'): the engine has no /agent/*
 *  there. The panel is ready once Firebase and App Check are; its one model
 *  is the box's Gemini; and a message runs in the page (hosted/geminiBox.ts),
 *  cloud Gemini calling the engine's MCP tools.
 *
 *  The hosted half is loaded with dynamic imports inside branches that are
 *  dead in the desktop build, so the desktop bundle never carries Firebase. */
import { useSyncExternalStore } from 'react'
import { ownerToken, subscribeOwner } from '../hosted/hostedFetch'
import { api, type AgentModelList, type AgentStatus } from './api'
import type { JobOptions, PublishPlanItem } from './types'

/** True in the hosted build only. */
export const hostedChat = import.meta.env.VITE_HOSTED === '1'

export type ChatAnswer = {
  reply: string
  model: string
  steps: { tool: string; arguments: Record<string, unknown>; result: string }[]
  plan: { items: PublishPlanItem[]; warnings: string[] } | null
}

/** Whether the panel can run, and on which model. */
export async function status(spec = ''): Promise<AgentStatus> {
  if (!hostedChat) return api.agentStatus(spec)
  const { firebaseConfigured } = await import('../hosted/firebase')
  if (!firebaseConfigured()) {
    return { ready: false, model: '', configured: '', reason: 'This page is not set up yet.', install: null }
  }
  try {
    const { boxModel } = await import('../hosted/geminiBox')
    const model = await boxModel()
    return { ready: true, model, configured: model, reason: '', install: null }
  } catch (e) {
    return {
      ready: false,
      model: '',
      configured: '',
      reason: e instanceof Error && e.message ? e.message : 'Gemini is not ready. Reload the page.',
      install: null
    }
  }
}

/** The panel's model list: on the web, the one Gemini model. */
export async function models(): Promise<AgentModelList> {
  if (!hostedChat) return api.agentModels()
  const { model } = await status()
  return {
    groups: [
      {
        id: 'gemini',
        label: 'Gemini',
        tier: 0,
        local: false,
        has_key: true,
        settings: false,
        message: '',
        models: model ? [{ spec: model, name: model, tools: true, note: 'Firebase AI Logic, in the cloud' }] : []
      }
    ],
    chosen: '',
    active: 'browser/gemini',
    default: model
  }
}

/** One message to the panel. */
export async function sendChat(
  message: string,
  history: { role: string; content: string }[],
  defaults?: JobOptions,
  model = '',
  where = ''
): Promise<ChatAnswer> {
  if (!hostedChat) return api.agentChat(message, history, defaults, model, where)
  const { sendBoxMessage } = await import('../hosted/geminiBox')
  return sendBoxMessage(message, history, defaults, where)
}

/** The engine's api with the panel's three calls routed here, so the
 *  panel's call sites read as they always have (api.agentStatus,
 *  api.agentModels, api.agentChat). */
export const chatApi: typeof api = { ...api, agentStatus: status, agentModels: models, agentChat: sendChat }

/** The words on the plan card when this visitor can't post (hosted, not the
 *  owner). In English; the panel passes them through t(). */
export const OWNER_ONLY_NOTE =
  "Posting is on only for the app's owner in this demo. In the desktop app this button posts to your accounts."

const noSubscribe = (): (() => void) => () => undefined
const yes = (): boolean => true
const isOwner = (): boolean => Boolean(ownerToken())

/** Whether the plan card's button may post. Always on the desktop; on the
 *  web only once the owner unlocked posting. */
export function usePosting(): { allowed: boolean; note: string } {
  const allowed = useSyncExternalStore(
    hostedChat ? subscribeOwner : noSubscribe,
    hostedChat ? isOwner : yes
  )
  return { allowed, note: allowed ? '' : OWNER_ONLY_NOTE }
}
