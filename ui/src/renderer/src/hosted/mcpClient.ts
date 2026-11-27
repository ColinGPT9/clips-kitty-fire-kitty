/** The AI Chat panel's way into Clips Kitty's own MCP server, at /mcp on the
 *  hosted engine (design section 3).
 *
 *  First choice: the official client, @modelcontextprotocol/client 2.4.0,
 *  `Client` over `StreamableHTTPClientTransport`. Its `fetch` option (a
 *  FetchLike, in the 2.4.0 typings) adds fresh App Check, visitor and owner
 *  headers to every request. Its version negotiation defaults to 'legacy':
 *  a plain `initialize` handshake (2025-11-25 asked, the server answers
 *  2025-06-18, which the client supports), with no 2026-07-28
 *  `server/discover` probe at all. ('auto' would probe first and fall back to
 *  initialize unless the server proved itself modern.)
 *
 *  Fallback, when the official client can't connect or list the tools: a
 *  small hand-written JSON-RPC client (initialize, tools/list, tools/call
 *  over POST, with the Mcp-Session-Id). It still drives the same server. */
import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client'
import { engineUrl, headers as hostedHeaders, plainHeaders } from './hostedFetch'

export interface McpTool {
  name: string
  title?: string
  description?: string
  inputSchema?: Record<string, unknown>
}

export interface McpResult {
  text: string
  isError: boolean
}

export interface McpLike {
  readonly kind: 'sdk' | 'fallback'
  listTools(): Promise<McpTool[]>
  callTool(name: string, args: Record<string, unknown>): Promise<McpResult>
}

export const CLIENT_INFO = { name: 'clips-kitty-fire-kitty', version: '1.0.0' }
/** What the hand-written client asks for; the server's own version. */
export const FALLBACK_PROTOCOL = '2025-06-18'

type FetchFn = (url: string | URL, init?: RequestInit) => Promise<Response>

/** fetch with the hosted headers on every request. */
export function withHostedHeaders(base: FetchFn, extra: () => Promise<Record<string, string>>): FetchFn {
  return async (url, init = {}) =>
    base(url, { ...init, headers: { ...plainHeaders(init.headers), ...(await extra()) } })
}

/** A tool result's text, all text parts joined. */
export function resultText(result: { content?: unknown; isError?: unknown }): McpResult {
  const parts = Array.isArray(result?.content) ? result.content : []
  const text = parts
    .map((p) => (p && typeof p === 'object' && (p as { type?: string }).type === 'text' ? String((p as { text?: unknown }).text ?? '') : ''))
    .filter(Boolean)
    .join('\n')
  return { text, isError: result?.isError === true }
}

// ---- the official client -------------------------------------------------------

export async function connectSdk(url: string, fetchFn: FetchFn): Promise<McpLike> {
  const client = new Client(CLIENT_INFO, { capabilities: {} })
  const transport = new StreamableHTTPClientTransport(new URL(url), { fetch: fetchFn })
  await client.connect(transport)
  return {
    kind: 'sdk',
    async listTools() {
      const out: McpTool[] = []
      let cursor: string | undefined
      do {
        const page = await client.listTools(cursor ? { cursor } : undefined)
        out.push(...(page.tools as McpTool[]))
        cursor = page.nextCursor
      } while (cursor)
      return out
    },
    async callTool(name, args) {
      return resultText(await client.callTool({ name, arguments: args }))
    }
  }
}

// ---- the hand-written fallback -------------------------------------------------

interface RpcResponse {
  result?: Record<string, unknown>
  error?: { code: number; message: string }
}

export function connectFallback(url: string, fetchFn: FetchFn): McpLike {
  let session = ''
  let nextId = 1
  let opened: Promise<void> | null = null

  const post = async (body: Record<string, unknown>): Promise<Response> =>
    fetchFn(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json, text/event-stream',
        ...(session ? { 'Mcp-Session-Id': session, 'MCP-Protocol-Version': FALLBACK_PROTOCOL } : {})
      },
      body: JSON.stringify(body)
    })

  const open = async (): Promise<void> => {
    session = ''
    const res = await post({
      jsonrpc: '2.0',
      id: nextId++,
      method: 'initialize',
      params: { protocolVersion: FALLBACK_PROTOCOL, capabilities: {}, clientInfo: CLIENT_INFO }
    })
    if (!res.ok) throw new Error(`The engine's MCP server refused to start (${res.status}).`)
    session = res.headers.get('mcp-session-id') ?? ''
    const body = (await res.json()) as RpcResponse
    if (body.error) throw new Error(body.error.message)
    await post({ jsonrpc: '2.0', method: 'notifications/initialized' })
  }

  const ensure = (): Promise<void> => {
    if (!opened) {
      opened = open()
      opened.catch(() => {
        opened = null
      })
    }
    return opened
  }

  const rpc = async (method: string, params: Record<string, unknown>, again = true): Promise<Record<string, unknown>> => {
    await ensure()
    const res = await post({ jsonrpc: '2.0', id: nextId++, method, params })
    if (res.status === 404 && again) {
      // The session expired (the engine restarted, or two hours passed).
      opened = null
      return rpc(method, params, false)
    }
    if (!res.ok) {
      const text = await res.text().catch(() => '')
      throw new Error(text.slice(0, 300) || `The engine's MCP server answered ${res.status}.`)
    }
    const body = (await res.json()) as RpcResponse
    if (body.error) throw new Error(body.error.message)
    return body.result ?? {}
  }

  return {
    kind: 'fallback',
    async listTools() {
      const out: McpTool[] = []
      let cursor: string | undefined
      do {
        const page = await rpc('tools/list', cursor ? { cursor } : {})
        out.push(...((page.tools as McpTool[]) ?? []))
        cursor = typeof page.nextCursor === 'string' ? page.nextCursor : undefined
      } while (cursor)
      return out
    },
    async callTool(name, args) {
      return resultText(await rpc('tools/call', { name, arguments: args }))
    }
  }
}

// ---- the page's one connection -------------------------------------------------

let current: Promise<{ mcp: McpLike; tools: McpTool[] }> | null = null

/** Connect (once), with the official client first and the fallback if it
 *  can't. The tool list comes with it, since the box needs both. */
export async function connectMcp(options: {
  url?: string
  fetch?: FetchFn
  headers?: () => Promise<Record<string, string>>
  sdk?: typeof connectSdk
} = {}): Promise<{ mcp: McpLike; tools: McpTool[] }> {
  const url = options.url ?? `${engineUrl()}/mcp`
  const fetchFn = withHostedHeaders(options.fetch ?? ((u, i) => fetch(u, i)), options.headers ?? hostedHeaders)
  try {
    const mcp = await (options.sdk ?? connectSdk)(url, fetchFn)
    return { mcp, tools: await mcp.listTools() }
  } catch {
    const mcp = connectFallback(url, fetchFn)
    return { mcp, tools: await mcp.listTools() }
  }
}

/** The page's connection, made on the first box message and kept. A failed
 *  one is made again next time. */
export function pageMcp(): Promise<{ mcp: McpLike; tools: McpTool[] }> {
  if (!current) {
    current = connectMcp()
    current.catch(() => {
      current = null
    })
  }
  return current
}

/** After a failure that may be the connection's: make a new one next time. */
export function dropPageMcp(): void {
  current = null
}
