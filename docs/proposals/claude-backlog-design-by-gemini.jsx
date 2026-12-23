import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import {
  LayoutGrid, List, Inbox, Terminal, Shield, Search, Play, Pause, Plus,
  GitBranch, FolderGit2, AlertTriangle, CheckCircle2, XCircle, Clock,
  Cpu, DollarSign, Lock, ChevronRight, ChevronDown, Sun, Moon, Command,
  Copy, Check, X, Send, GitPullRequest, GitMerge, RotateCcw, Square,
  Filter, Sliders, FileCode2, Sparkles, ArrowUpRight, Trash2, Menu,
  Eye, Activity, Layers, Zap, MessageSquare, ShieldAlert, ShieldCheck,
  TerminalSquare, ChevronLeft, MoreHorizontal, ArrowUpDown, RefreshCw
} from 'lucide-react';

// --- Design Tokens & Theme Helper ---
const getThemeVars = (dark) => dark ? {
  '--bg-canvas': '#0b0c0f',
  '--bg-surface': '#121318',
  '--bg-card': '#171920',
  '--bg-elevated': '#1d2029',
  '--bg-hover': '#21242f',
  '--border-hairline': '#252833',
  '--border-strong': '#343846',
  '--text-primary': '#eceef4',
  '--text-secondary': '#8b90a0',
  '--text-muted': '#5c6172',
  '--accent-brand': '#d97757',
  '--accent-brand-soft': 'rgba(217, 119, 87, 0.14)',
  '--accent-amber': '#f59e0b',
  '--accent-amber-soft': 'rgba(245, 158, 11, 0.14)',
  '--accent-emerald': '#10b981',
  '--accent-emerald-soft': 'rgba(16, 185, 129, 0.14)',
  '--accent-indigo': '#6366f1',
  '--accent-indigo-soft': 'rgba(99, 102, 241, 0.14)',
  '--accent-rose': '#ef4444',
  '--accent-rose-soft': 'rgba(239, 68, 68, 0.14)',
  '--diff-add-bg': 'rgba(16, 185, 129, 0.12)',
  '--diff-add-text': '#6ee7b7',
  '--diff-del-bg': 'rgba(239, 68, 68, 0.12)',
  '--diff-del-text': '#fca5a5',
} : {
  '--bg-canvas': '#f5f6f8',
  '--bg-surface': '#ffffff',
  '--bg-card': '#ffffff',
  '--bg-elevated': '#f0f1f5',
  '--bg-hover': '#e9ebf0',
  '--border-hairline': '#e2e5ec',
  '--border-strong': '#cbd0dc',
  '--text-primary': '#111318',
  '--text-secondary': '#555b6e',
  '--text-muted': '#8a91a4',
  '--accent-brand': '#c8603f',
  '--accent-brand-soft': 'rgba(200, 96, 63, 0.10)',
  '--accent-amber': '#d97706',
  '--accent-amber-soft': 'rgba(217, 119, 6, 0.10)',
  '--accent-emerald': '#059669',
  '--accent-emerald-soft': 'rgba(5, 150, 105, 0.10)',
  '--accent-indigo': '#4f46e5',
  '--accent-indigo-soft': 'rgba(79, 70, 229, 0.10)',
  '--accent-rose': '#dc2626',
  '--accent-rose-soft': 'rgba(220, 38, 38, 0.10)',
  '--diff-add-bg': 'rgba(16, 185, 129, 0.14)',
  '--diff-add-text': '#065f46',
  '--diff-del-bg': 'rgba(239, 68, 68, 0.14)',
  '--diff-del-text': '#991b1b',
};

const REPOS = [
  { id: 'all', name: 'All repositories', branch: 'multi-repo' },
  { id: 'acme/api-server', name: 'acme/api-server', branch: 'main' },
  { id: 'acme/web-dashboard', name: 'acme/web-dashboard', branch: 'main' },
  { id: 'acme/cli-runner', name: 'acme/cli-runner', branch: 'main' },
];

const COLUMNS = [
  { id: 'backlog', label: 'Backlog', color: 'var(--text-secondary)', dot: '#6b7280' },
  { id: 'planning', label: 'Planning', color: 'var(--accent-indigo)', dot: '#6366f1' },
  { id: 'running', label: 'Running', color: 'var(--accent-brand)', dot: '#d97757' },
  { id: 'needs_you', label: 'Needs You', color: 'var(--accent-amber)', dot: '#f59e0b' },
  { id: 'review', label: 'Review / PR', color: 'var(--accent-emerald)', dot: '#10b981' },
  { id: 'done', label: 'Done', color: 'var(--text-muted)', dot: '#52525b' },
];

const AGENT_PRESETS = [
  { id: 'coder-sonnet', label: 'coder · sonnet', model: 'claude-sonnet-4-5', role: 'coder' },
  { id: 'architect-opus', label: 'architect · opus', model: 'claude-opus-4-1', role: 'architect' },
  { id: 'test-runner-haiku', label: 'test-runner · haiku', model: 'claude-haiku-3-5', role: 'test-runner' },
  { id: 'reviewer-sonnet', label: 'reviewer · sonnet', model: 'claude-sonnet-4-5', role: 'reviewer' },
];

const PRIORITY_META = {
  urgent: { label: 'Urgent', rank: 4, color: 'var(--accent-rose)', bars: 4 },
  high: { label: 'High', rank: 3, color: 'var(--accent-amber)', bars: 3 },
  medium: { label: 'Medium', rank: 2, color: 'var(--accent-indigo)', bars: 2 },
  low: { label: 'Low', rank: 1, color: 'var(--text-muted)', bars: 1 },
};

const formatDuration = (sec) => {
  if (!sec || sec <= 0) return '00m 00s';
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, '0')}m ${String(s).padStart(2, '0')}s`;
};

const nowTime = () => {
  const d = new Date();
  return d.toTimeString().slice(0, 8);
};

// --- Initial Pre-Seeded Tasks (14 realistic tasks across 3 repos & all 6 columns) ---
const INITIAL_TASKS = [
  {
    id: 'CLB-101',
    repo: 'acme/api-server',
    title: 'Implement JWT refresh token rotation with reuse detection',
    status: 'running',
    priority: 'urgent',
    agent: 'coder · sonnet',
    permissionMode: 'auto',
    branch: 'agent/clb-101-jwt-rotation',
    worktree: '.claude/worktrees/clb-101',
    isolated: true,
    blockedBy: [],
    currentStep: 'Edit src/auth/jwt.ts',
    contextPct: 62,
    runtimeSec: 258,
    cost: 0.48,
    budget: 2.00,
    checks: 'running',
    prNumber: null,
    prompt: 'Add rotating refresh tokens backed by Redis/Postgres token family tracking. Detect token reuse, revoke the entire family immediately, and return 401 with code TOKEN_REUSED. Maintain backward compatibility with active access tokens.',
    acceptance: [
      { id: 'a1', text: 'Generate cryptographically random jti per refresh token', done: true },
      { id: 'a2', text: 'Revoke full token family on stale token replay', done: true },
      { id: 'a3', text: 'Unit & integration tests covering concurrent refresh race', done: false },
    ],
    contextFiles: ['CLAUDE.md', '.claude/rules/api.md', 'src/auth/jwt.ts', 'src/auth/sessionStore.ts'],
    trace: [
      { id: 't1', time: '03:40:12', type: 'SubagentStart', tool: 'Explore', args: 'auth module & token store', output: 'Mapped 6 files across src/auth/', duration: '420ms', status: 'ok' },
      { id: 't2', time: '03:41:05', type: 'Read', tool: 'Read', args: 'src/auth/jwt.ts', output: 'Read 214 lines (tokens, sign, verify)', duration: '18ms', status: 'ok' },
      { id: 't3', time: '03:42:30', type: 'Edit', tool: 'Edit', args: 'src/auth/jwt.ts (+48 / -12)', output: 'Added rotateRefreshToken() with familyId check', duration: '95ms', status: 'ok' },
      { id: 't4', time: '03:43:54', type: 'PostToolUse', tool: 'Hook', args: 'prettier --write src/auth/jwt.ts', output: 'Formatted in 112ms', duration: '112ms', status: 'ok' },
      { id: 't5', time: '03:44:22', type: 'Bash', tool: 'Bash', args: 'pnpm test src/auth/jwt.test.ts', output: '11 passed, 1 failed (race condition assertion)', duration: '3.4s', status: 'warn' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 44, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'pass', ms: 12, matcher: 'Edit|Write|Bash' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'pass', ms: 112, matcher: 'Edit(*.ts)' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: ['postgres-schema (read)', 'redis-inspect (ping)'],
  },
  {
    id: 'CLB-102',
    repo: 'acme/web-dashboard',
    title: 'Virtualized trace log viewer with instant regex filtering',
    status: 'running',
    priority: 'high',
    agent: 'coder · sonnet',
    permissionMode: 'auto',
    branch: 'agent/clb-102-virtual-logs',
    worktree: '.claude/worktrees/clb-102',
    isolated: true,
    blockedBy: [],
    currentStep: 'Bash: pnpm test TraceViewer',
    contextPct: 48,
    runtimeSec: 184,
    cost: 0.31,
    budget: 1.50,
    checks: 'running',
    prNumber: null,
    prompt: 'Replace DOM-heavy log list in TraceViewer.tsx with a windowed virtualizer handling 50k+ rows at 60fps. Support live regex highlighting and auto-scroll lock when scrolled up.',
    acceptance: [
      { id: 'a1', text: 'Render 50,000 log lines with <16ms frame time', done: true },
      { id: 'a2', text: 'Regex search highlights matching spans cleanly', done: true },
      { id: 'a3', text: 'Sticky tail auto-pauses when user scrolls up', done: false },
    ],
    contextFiles: ['CLAUDE.md', 'src/components/TraceViewer.tsx', 'src/hooks/useVirtualList.ts'],
    trace: [
      { id: 't1', time: '03:41:40', type: 'Grep', tool: 'Grep', args: 'TraceViewer', output: '4 matches across src/components/', duration: '31ms', status: 'ok' },
      { id: 't2', time: '03:42:18', type: 'Write', tool: 'Write', args: 'src/hooks/useVirtualList.ts', output: 'Created hook (89 lines)', duration: '64ms', status: 'ok' },
      { id: 't3', time: '03:43:12', type: 'Edit', tool: 'Edit', args: 'src/components/TraceViewer.tsx', output: 'Integrated windowed row rendering', duration: '88ms', status: 'ok' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 38, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'pass', ms: 9, matcher: 'Edit|Write' },
      { phase: 'PostToolUse', name: 'eslint-fix', status: 'pass', ms: 240, matcher: 'Edit(*.tsx)' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: ['playwright-mcp (screenshot)'],
  },
  {
    id: 'CLB-103',
    repo: 'acme/cli-runner',
    title: 'Add parallel worktree garbage collector command',
    status: 'running',
    priority: 'medium',
    agent: 'test-runner · haiku',
    permissionMode: 'auto',
    branch: 'agent/clb-103-worktree-gc',
    worktree: '.claude/worktrees/clb-103',
    isolated: true,
    blockedBy: [],
    currentStep: 'Edit cmd/gc.go',
    contextPct: 34,
    runtimeSec: 92,
    cost: 0.09,
    budget: 1.00,
    checks: 'running',
    prNumber: null,
    prompt: 'Implement `cb gc` subcommand that detects stale .claude/worktrees directories whose PRs are merged or abandoned >7 days, removes git worktree refs, and prints reclaimed disk space.',
    acceptance: [
      { id: 'a1', text: 'Support --dry-run flag with table output', done: true },
      { id: 'a2', text: 'Never delete worktrees with uncommitted changes unless --force', done: false },
    ],
    contextFiles: ['CLAUDE.md', 'cmd/root.go', 'cmd/gc.go'],
    trace: [
      { id: 't1', time: '03:43:20', type: 'Read', tool: 'Read', args: 'cmd/root.go', output: 'Read 118 lines', duration: '12ms', status: 'ok' },
      { id: 't2', time: '03:44:01', type: 'Edit', tool: 'Edit', args: 'cmd/gc.go (+64 / -0)', output: 'Scaffolded cobra command & dry-run printer', duration: '45ms', status: 'ok' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 29, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'pass', ms: 8, matcher: 'Edit|Bash' },
      { phase: 'PostToolUse', name: 'gofmt', status: 'pass', ms: 54, matcher: 'Edit(*.go)' },
      { phase: 'Stop', name: 'go-test-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: [],
  },
  {
    id: 'CLB-104',
    repo: 'acme/api-server',
    title: 'Deploy Prisma migration for api_keys.scopes column',
    status: 'needs_you',
    priority: 'urgent',
    agent: 'coder · sonnet',
    permissionMode: 'manual',
    branch: 'agent/clb-104-apikey-scopes',
    worktree: '.claude/worktrees/clb-104',
    isolated: true,
    blockedBy: [],
    currentStep: 'Awaiting PermissionRequest',
    contextPct: 55,
    runtimeSec: 312,
    cost: 0.62,
    budget: 2.00,
    checks: 'pending',
    prNumber: null,
    gateReason: 'PermissionRequest',
    gateSummary: 'Bash: npx prisma migrate deploy --schema=./prisma/schema.prisma',
    gateRisk: 'high',
    gateDetail: 'Agent is requesting permission to execute a database migration command against the staging database connection defined in .env.staging.',
    gateArgs: {
      tool: 'Bash',
      command: 'npx prisma migrate deploy --schema=./prisma/schema.prisma',
      target: 'staging-db (postgres://...@db.internal:5432/acme_staging)',
      migration: '20261223_add_apikey_scopes_jsonb/migration.sql',
    },
    prompt: 'Add JSONB `scopes` column with default `["read"]` to `api_keys` table and backfill existing service tokens.',
    acceptance: [
      { id: 'a1', text: 'Create non-locking Prisma migration with default value', done: true },
      { id: 'a2', text: 'Verify migration applies cleanly on staging', done: false },
    ],
    contextFiles: ['CLAUDE.md', 'prisma/schema.prisma', 'prisma/migrations/20261223_add_apikey_scopes_jsonb/migration.sql'],
    trace: [
      { id: 't1', time: '03:39:10', type: 'Edit', tool: 'Edit', args: 'prisma/schema.prisma', output: 'Added scopes Json @default("[\"read\"]")', duration: '42ms', status: 'ok' },
      { id: 't2', time: '03:40:04', type: 'Bash', tool: 'Bash', args: 'npx prisma migrate dev --create-only', output: 'Generated migration SQL', duration: '2.1s', status: 'ok' },
      { id: 't3', time: '03:41:12', type: 'PermissionRequest', tool: 'Bash', args: 'npx prisma migrate deploy', output: 'PAUSED: Requires human approval (PreToolUse policy)', duration: '—', status: 'amber' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 40, matcher: '*' },
      { phase: 'PreToolUse', name: 'migration-gate', status: 'fail', ms: 18, matcher: 'Bash(*migrate*)' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'skipped', ms: 0, matcher: 'Edit' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: ['postgres-schema (read)'],
  },
  {
    id: 'CLB-109',
    repo: 'acme/api-server',
    title: 'WebSocket distributed rate-limiter refactor',
    status: 'needs_you',
    priority: 'high',
    agent: 'architect · opus',
    permissionMode: 'plan',
    branch: 'agent/clb-109-ws-ratelimit',
    worktree: '.claude/worktrees/clb-109',
    isolated: true,
    blockedBy: [],
    currentStep: 'Awaiting Plan Sign-Off',
    contextPct: 41,
    runtimeSec: 196,
    cost: 0.94,
    budget: 3.00,
    checks: 'pending',
    prNumber: null,
    gateReason: 'Plan Sign-Off',
    gateSummary: 'Proposed 4-step sliding window Lua script architecture',
    gateRisk: 'medium',
    gateDetail: 'Plan Mode completed read-only analysis. Review and approve the implementation plan below before Edit/Write tools are unlocked.',
    gatePlan: [
      'Introduce atomic Redis Lua sliding-window counter in src/ws/rateLimiter.ts',
      'Replace per-pod in-memory Map in src/ws/gateway.ts with shared limiter interface',
      'Emit structured 429 close frame with retryAfterMs payload for SDK backoff',
      'Add chaos test simulating Redis timeout with fail-open local circuit breaker',
    ],
    prompt: 'Design and implement a distributed WebSocket message rate limiter using Redis so limits hold consistently across all API replicas.',
    acceptance: [
      { id: 'a1', text: 'Architecture plan approved by engineer', done: false },
      { id: 'a2', text: 'Atomic Lua script prevents race conditions', done: false },
      { id: 'a3', text: 'Fail-open fallback if Redis latency exceeds 50ms', done: false },
    ],
    contextFiles: ['CLAUDE.md', 'src/ws/gateway.ts', 'src/redis/client.ts'],
    trace: [
      { id: 't1', time: '03:38:00', type: 'Read', tool: 'Read', args: 'src/ws/gateway.ts', output: 'Read 340 lines', duration: '24ms', status: 'ok' },
      { id: 't2', time: '03:39:42', type: 'PermissionRequest', tool: 'PlanMode', args: 'ExitPlanMode', output: 'PAUSED: Waiting for human plan sign-off', duration: '—', status: 'amber' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 35, matcher: '*' },
      { phase: 'PreToolUse', name: 'plan-readonly-lock', status: 'pass', ms: 6, matcher: 'Edit|Write' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'skipped', ms: 0, matcher: 'Edit' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: ['redis-inspect (info)'],
  },
  {
    id: 'CLB-112',
    repo: 'acme/web-dashboard',
    title: 'Add SENTRY_DSN placeholder to .env.example',
    status: 'needs_you',
    priority: 'medium',
    agent: 'coder · sonnet',
    permissionMode: 'manual',
    branch: 'agent/clb-112-sentry-env',
    worktree: '.claude/worktrees/clb-112',
    isolated: true,
    blockedBy: [],
    currentStep: 'Blocked by protected path rule',
    contextPct: 22,
    runtimeSec: 48,
    cost: 0.11,
    budget: 0.75,
    checks: 'pending',
    prNumber: null,
    gateReason: 'PermissionRequest',
    gateSummary: 'Edit .env.example (matches deny rule Edit(/.env*))',
    gateRisk: 'low',
    gateDetail: 'A deny rule in .claude/settings.json protects env files. The agent only wants to append a non-secret placeholder key.',
    gateArgs: {
      tool: 'Edit',
      path: '.env.example',
      diff: '+ VITE_SENTRY_DSN=https://examplePublicKey@o0.ingest.sentry.io/0',
    },
    prompt: 'Document the new VITE_SENTRY_DSN variable in .env.example and link it in README.md setup steps.',
    acceptance: [
      { id: 'a1', text: 'Append placeholder key to .env.example', done: false },
      { id: 'a2', text: 'Update README.md observability section', done: true },
    ],
    contextFiles: ['CLAUDE.md', 'README.md', '.env.example'],
    trace: [
      { id: 't1', time: '03:43:10', type: 'Edit', tool: 'Edit', args: 'README.md', output: 'Added Sentry setup paragraph', duration: '31ms', status: 'ok' },
      { id: 't2', time: '03:43:45', type: 'PermissionRequest', tool: 'Edit', args: '.env.example', output: 'PAUSED: Protected path rule Edit(/.env*)', duration: '—', status: 'amber' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 28, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'fail', ms: 5, matcher: 'Edit(/.env*)' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'skipped', ms: 0, matcher: 'Edit' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: [],
  },
  {
    id: 'CLB-105',
    repo: 'acme/api-server',
    title: 'Design webhook exponential backoff & dead-letter schema',
    status: 'planning',
    priority: 'high',
    agent: 'architect · opus',
    permissionMode: 'plan',
    branch: 'agent/clb-105-webhook-dlq',
    worktree: '.claude/worktrees/clb-105',
    isolated: true,
    blockedBy: [],
    currentStep: 'Reading src/webhooks/dispatcher.ts',
    contextPct: 29,
    runtimeSec: 114,
    cost: 0.41,
    budget: 2.50,
    checks: 'pending',
    prNumber: null,
    prompt: 'Analyze current webhook delivery failures and produce a plan for exponential backoff retries (max 8 attempts) and a dead-letter replay endpoint.',
    acceptance: [
      { id: 'a1', text: 'Define DLQ table schema & retention policy', done: false },
      { id: 'a2', text: 'Document idempotency header contract', done: false },
    ],
    contextFiles: ['CLAUDE.md', 'src/webhooks/dispatcher.ts'],
    trace: [
      { id: 't1', time: '03:42:55', type: 'SubagentStart', tool: 'Explore', args: 'src/webhooks/**', output: 'Found 4 files, 1 test suite', duration: '310ms', status: 'ok' },
      { id: 't2', time: '03:43:35', type: 'Read', tool: 'Read', args: 'src/webhooks/dispatcher.ts', output: 'Read 198 lines', duration: '15ms', status: 'ok' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 33, matcher: '*' },
      { phase: 'PreToolUse', name: 'plan-readonly-lock', status: 'pass', ms: 4, matcher: 'Edit|Write' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'skipped', ms: 0, matcher: 'Edit' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: [],
  },
  {
    id: 'CLB-110',
    repo: 'acme/cli-runner',
    title: 'Plan streaming JSONL output mode for CI pipelines',
    status: 'planning',
    priority: 'medium',
    agent: 'architect · opus',
    permissionMode: 'plan',
    branch: 'agent/clb-110-jsonl-stream',
    worktree: '.claude/worktrees/clb-110',
    isolated: true,
    blockedBy: [],
    currentStep: 'Grep: stdout formatter usages',
    contextPct: 19,
    runtimeSec: 65,
    cost: 0.22,
    budget: 1.50,
    checks: 'pending',
    prNumber: null,
    prompt: 'Draft an event schema for `--format jsonl` so GitHub Actions can parse token counts, cost, and tool calls in real time.',
    acceptance: [
      { id: 'a1', text: 'Define versioned JSONL event envelope', done: false },
    ],
    contextFiles: ['CLAUDE.md', 'internal/output/printer.go'],
    trace: [
      { id: 't1', time: '03:43:50', type: 'Grep', tool: 'Grep', args: 'fmt.Print', output: '22 occurrences in internal/output/', duration: '28ms', status: 'ok' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 25, matcher: '*' },
      { phase: 'PreToolUse', name: 'plan-readonly-lock', status: 'pass', ms: 4, matcher: 'Edit|Write' },
      { phase: 'PostToolUse', name: 'gofmt', status: 'skipped', ms: 0, matcher: 'Edit' },
      { phase: 'Stop', name: 'go-test-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: [],
  },
  {
    id: 'CLB-106',
    repo: 'acme/web-dashboard',
    title: 'Keyboard-first command palette & global shortcuts',
    status: 'review',
    priority: 'high',
    agent: 'coder · sonnet',
    permissionMode: 'auto',
    branch: 'agent/clb-106-cmd-palette',
    worktree: '.claude/worktrees/clb-106',
    isolated: true,
    blockedBy: [],
    currentStep: 'PR #418 ready · 24/24 tests passing',
    contextPct: 71,
    runtimeSec: 412,
    cost: 0.74,
    budget: 2.00,
    checks: 'pass',
    prNumber: 418,
    diffStats: { add: 142, del: 38, files: 2 },
    diffFiles: [
      {
        path: 'src/components/CommandPalette.tsx',
        add: 118,
        del: 12,
        lines: [
          { type: 'ctx', ln: 14, text: 'export function CommandPalette({ open, onClose }) {' },
          { type: 'del', ln: 15, text: '  const [q, setQ] = useState("");' },
          { type: 'add', ln: 15, text: '  const [query, setQuery] = useState("");' },
          { type: 'add', ln: 16, text: '  const deferredQuery = useDeferredValue(query);' },
          { type: 'add', ln: 17, text: '  const inputRef = useRef<HTMLInputElement>(null);' },
          { type: 'ctx', ln: 18, text: '' },
          { type: 'add', ln: 19, text: '  useEffect(() => {' },
          { type: 'add', ln: 20, text: '    if (open) inputRef.current?.focus();' },
          { type: 'add', ln: 21, text: '  }, [open]);' },
          { type: 'ctx', ln: 22, text: '' },
          { type: 'ctx', ln: 23, text: '  const results = useMemo(() => {' },
          { type: 'del', ln: 24, text: '    return actions.filter((a) => a.label.includes(q));' },
          { type: 'add', ln: 24, text: '    return fuzzyRank(actions, deferredQuery);' },
          { type: 'ctx', ln: 25, text: '  }, [actions, deferredQuery]);' },
        ],
      },
      {
        path: 'src/hooks/useHotkeys.ts',
        add: 24,
        del: 26,
        lines: [
          { type: 'ctx', ln: 1, text: 'export function useHotkeys(binding: string, cb: () => void) {' },
          { type: 'add', ln: 2, text: '  const isMac = typeof navigator !== "undefined" && /Mac/.test(navigator.platform);' },
          { type: 'del', ln: 3, text: '  window.addEventListener("keydown", handler);' },
          { type: 'add', ln: 3, text: '  useEffect(() => {' },
          { type: 'add', ln: 4, text: '    window.addEventListener("keydown", handler);' },
          { type: 'add', ln: 5, text: '    return () => window.removeEventListener("keydown", handler);' },
          { type: 'add', ln: 6, text: '  }, [binding, cb]);' },
          { type: 'ctx', ln: 7, text: '}' },
        ],
      },
    ],
    prompt: 'Upgrade CommandPalette with fuzzy ranking, deferred filtering, and automatic focus restoration.',
    acceptance: [
      { id: 'a1', text: 'Fuzzy match across task IDs, titles, and commands', done: true },
      { id: 'a2', text: 'Properly clean up keydown listeners on unmount', done: true },
    ],
    contextFiles: ['CLAUDE.md', 'src/components/CommandPalette.tsx', 'src/hooks/useHotkeys.ts'],
    trace: [
      { id: 't1', time: '03:32:10', type: 'Edit', tool: 'Edit', args: 'src/components/CommandPalette.tsx', output: 'Added fuzzyRank & useDeferredValue', duration: '110ms', status: 'ok' },
      { id: 't2', time: '03:35:40', type: 'Bash', tool: 'Bash', args: 'pnpm test --run', output: '24/24 tests passed in 2.8s', duration: '2.8s', status: 'ok' },
      { id: 't3', time: '03:36:12', type: 'Stop', tool: 'Hook', args: 'test-quality-gate', output: 'All checks green. PR #418 opened.', duration: '140ms', status: 'ok' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 34, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'pass', ms: 10, matcher: 'Edit|Write' },
      { phase: 'PostToolUse', name: 'eslint-fix', status: 'pass', ms: 185, matcher: 'Edit(*.tsx)' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'pass', ms: 2800, matcher: 'onFinish' },
    ],
    mcpCalls: ['github-mcp (create_pr)'],
  },
  {
    id: 'CLB-107',
    repo: 'acme/api-server',
    title: 'Fix N+1 query in /v1/projects/:id/metrics endpoint',
    status: 'review',
    priority: 'medium',
    agent: 'reviewer · sonnet',
    permissionMode: 'auto',
    branch: 'agent/clb-107-metrics-nplus1',
    worktree: '.claude/worktrees/clb-107',
    isolated: true,
    blockedBy: [],
    currentStep: 'PR #419 ready · p95 dropped 420ms → 38ms',
    contextPct: 58,
    runtimeSec: 285,
    cost: 0.52,
    budget: 1.50,
    checks: 'pass',
    prNumber: 419,
    diffStats: { add: 32, del: 19, files: 1 },
    diffFiles: [
      {
        path: 'src/routes/metrics.ts',
        add: 32,
        del: 19,
        lines: [
          { type: 'ctx', ln: 42, text: 'async function getProjectMetrics(projectId: string) {' },
          { type: 'del', ln: 43, text: '  const runs = await db.runs.findMany({ where: { projectId } });' },
          { type: 'del', ln: 44, text: '  const enriched = await Promise.all(runs.map(r => db.usage.findFirst({ where: { runId: r.id } })));' },
          { type: 'add', ln: 43, text: '  const runs = await db.runs.findMany({' },
          { type: 'add', ln: 44, text: '    where: { projectId },' },
          { type: 'add', ln: 45, text: '    include: { usage: true },' },
          { type: 'add', ln: 46, text: '    orderBy: { createdAt: "desc" },' },
          { type: 'add', ln: 47, text: '    take: 100,' },
          { type: 'add', ln: 48, text: '  });' },
          { type: 'ctx', ln: 49, text: '  return summarizeMetrics(runs);' },
          { type: 'ctx', ln: 50, text: '}' },
        ],
      },
    ],
    prompt: 'Eliminate N+1 database roundtrips when loading usage metrics per project.',
    acceptance: [
      { id: 'a1', text: 'Single joined Prisma query replaces loop', done: true },
      { id: 'a2', text: 'Benchmark confirms >5x latency improvement', done: true },
    ],
    contextFiles: ['CLAUDE.md', 'src/routes/metrics.ts'],
    trace: [
      { id: 't1', time: '03:29:14', type: 'Edit', tool: 'Edit', args: 'src/routes/metrics.ts', output: 'Replaced map loop with Prisma include', duration: '65ms', status: 'ok' },
      { id: 't2', time: '03:31:02', type: 'Bash', tool: 'Bash', args: 'pnpm test metrics.test.ts', output: '14/14 passed', duration: '1.9s', status: 'ok' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 31, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'pass', ms: 8, matcher: 'Edit' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'pass', ms: 90, matcher: 'Edit(*.ts)' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'pass', ms: 1920, matcher: 'onFinish' },
    ],
    mcpCalls: ['postgres-schema (explain)', 'github-mcp (create_pr)'],
  },
  {
    id: 'CLB-108',
    repo: 'acme/api-server',
    title: 'Generate OpenAPI 3.1 spec from Zod route schemas',
    status: 'backlog',
    priority: 'medium',
    agent: 'coder · sonnet',
    permissionMode: 'auto',
    branch: 'agent/clb-108-openapi',
    worktree: '.claude/worktrees/clb-108',
    isolated: true,
    blockedBy: [],
    currentStep: 'Queued · Ready for auto-dispatch',
    contextPct: 0,
    runtimeSec: 0,
    cost: 0,
    budget: 1.50,
    checks: 'pending',
    prNumber: null,
    prompt: 'Wire @asteasolutions/zod-to-openapi to emit /openapi.json automatically during build and expose a Swagger UI route behind admin auth.',
    acceptance: [
      { id: 'a1', text: 'All /v1 routes documented in openapi.json', done: false },
      { id: 'a2', text: 'CI check fails if spec drifts from Zod schemas', done: false },
    ],
    contextFiles: ['CLAUDE.md', 'src/routes/index.ts'],
    trace: [],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'skipped', ms: 0, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'skipped', ms: 0, matcher: 'Edit|Write' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'skipped', ms: 0, matcher: 'Edit' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: [],
  },
  {
    id: 'CLB-111',
    repo: 'acme/api-server',
    title: 'Enforce scope-based RBAC middleware on admin routes',
    status: 'backlog',
    priority: 'high',
    agent: 'coder · sonnet',
    permissionMode: 'auto',
    branch: 'agent/clb-111-rbac-scopes',
    worktree: '.claude/worktrees/clb-111',
    isolated: true,
    blockedBy: ['CLB-104'],
    currentStep: 'Waiting on dependency',
    contextPct: 0,
    runtimeSec: 0,
    cost: 0,
    budget: 2.00,
    checks: 'pending',
    prNumber: null,
    prompt: 'Once api_keys.scopes migration (CLB-104) lands, enforce `requireScope("admin:write")` across all mutating admin endpoints.',
    acceptance: [
      { id: 'a1', text: 'Return 403 INSUFFICIENT_SCOPE when key lacks scope', done: false },
      { id: 'a2', text: 'Add matrix test for read/write/admin scopes', done: false },
    ],
    contextFiles: ['CLAUDE.md', 'src/middleware/auth.ts'],
    trace: [],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'skipped', ms: 0, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'skipped', ms: 0, matcher: 'Edit|Write' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'skipped', ms: 0, matcher: 'Edit' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: [],
  },
  {
    id: 'CLB-113',
    repo: 'acme/web-dashboard',
    title: 'Export monthly agent spend report as CSV',
    status: 'backlog',
    priority: 'low',
    agent: 'test-runner · haiku',
    permissionMode: 'auto',
    branch: 'agent/clb-113-csv-export',
    worktree: '.claude/worktrees/clb-113',
    isolated: true,
    blockedBy: [],
    currentStep: 'Queued · Ready',
    contextPct: 0,
    runtimeSec: 0,
    cost: 0,
    budget: 0.75,
    checks: 'pending',
    prNumber: null,
    prompt: 'Add an "Export CSV" button in the billing panel that downloads daily token usage and cost breakdown per repository.',
    acceptance: [
      { id: 'a1', text: 'Escape commas and quotes per RFC 4180', done: false },
    ],
    contextFiles: ['CLAUDE.md'],
    trace: [],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'skipped', ms: 0, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'skipped', ms: 0, matcher: 'Edit|Write' },
      { phase: 'PostToolUse', name: 'auto-format', status: 'skipped', ms: 0, matcher: 'Edit' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
    ],
    mcpCalls: [],
  },
  {
    id: 'CLB-099',
    repo: 'acme/cli-runner',
    title: 'Support --worktree-dir flag in cb run',
    status: 'done',
    priority: 'medium',
    agent: 'coder · sonnet',
    permissionMode: 'auto',
    branch: 'agent/clb-099-worktree-flag',
    worktree: 'cleaned up',
    isolated: true,
    blockedBy: [],
    currentStep: 'Merged PR #412 · Worktree cleaned',
    contextPct: 44,
    runtimeSec: 178,
    cost: 0.28,
    budget: 1.00,
    checks: 'pass',
    prNumber: 412,
    prompt: 'Allow overriding default .claude/worktrees location via CLI flag or env var CB_WORKTREE_DIR.',
    acceptance: [
      { id: 'a1', text: 'Flag takes precedence over env var', done: true },
      { id: 'a2', text: 'Docs updated in README.md', done: true },
    ],
    contextFiles: ['CLAUDE.md', 'cmd/run.go'],
    trace: [
      { id: 't1', time: '02:51:10', type: 'Stop', tool: 'Hook', args: 'go-test-gate', output: 'Merged #412 and pruned worktree', duration: '1.1s', status: 'ok' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 22, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'pass', ms: 7, matcher: 'Edit' },
      { phase: 'PostToolUse', name: 'gofmt', status: 'pass', ms: 48, matcher: 'Edit(*.go)' },
      { phase: 'Stop', name: 'go-test-gate', status: 'pass', ms: 1120, matcher: 'onFinish' },
    ],
    mcpCalls: ['github-mcp (merge_pr)'],
  },
  {
    id: 'CLB-100',
    repo: 'acme/web-dashboard',
    title: 'Dark/light theme token contrast audit',
    status: 'done',
    priority: 'low',
    agent: 'reviewer · sonnet',
    permissionMode: 'auto',
    branch: 'agent/clb-100-contrast',
    worktree: 'cleaned up',
    isolated: true,
    blockedBy: [],
    currentStep: 'Merged PR #415 · Worktree cleaned',
    contextPct: 31,
    runtimeSec: 122,
    cost: 0.19,
    budget: 0.75,
    checks: 'pass',
    prNumber: 415,
    prompt: 'Ensure all secondary text and badges meet WCAG AA 4.5:1 contrast ratio across both themes.',
    acceptance: [
      { id: 'a1', text: 'Audit dark & light CSS variables', done: true },
    ],
    contextFiles: ['CLAUDE.md', 'src/styles/tokens.css'],
    trace: [
      { id: 't1', time: '03:08:40', type: 'Stop', tool: 'Hook', args: 'test-quality-gate', output: 'Merged #415 and cleaned up worktree', duration: '940ms', status: 'ok' },
    ],
    hooks: [
      { phase: 'SessionStart', name: 'load-claude-md', status: 'pass', ms: 24, matcher: '*' },
      { phase: 'PreToolUse', name: 'secret-guard', status: 'pass', ms: 6, matcher: 'Edit' },
      { phase: 'PostToolUse', name: 'eslint-fix', status: 'pass', ms: 110, matcher: 'Edit' },
      { phase: 'Stop', name: 'test-quality-gate', status: 'pass', ms: 940, matcher: 'onFinish' },
    ],
    mcpCalls: [],
  },
];

const SIM_STEPS = [
  { type: 'Read', tool: 'Read', args: 'src/index.ts', output: 'Read 142 lines' },
  { type: 'Grep', tool: 'Grep', args: 'TODO|FIXME', output: '0 blocking issues found' },
  { type: 'Edit', tool: 'Edit', args: 'src/core/handler.ts (+14 / -4)', output: 'Refactored error boundary' },
  { type: 'Bash', tool: 'Bash', args: 'pnpm test --watch=false', output: '18 passed, 0 failed' },
  { type: 'PostToolUse', tool: 'Hook', args: 'prettier --write .', output: 'No formatting drift' },
];

// --- Utility Components ---
function PriorityBars({ priority }) {
  const meta = PRIORITY_META[priority] || PRIORITY_META.medium;
  return (
    <div className="flex items-end gap-[2px] h-3" title={`Priority: ${meta.label}`}>
      {[1, 2, 3, 4].map((i) => (
        <span
          key={i}
          style={{
            height: `${i * 3}px`,
            width: '2.5px',
            borderRadius: '1px',
            backgroundColor: i <= meta.bars ? meta.color : 'var(--border-strong)',
          }}
        />
      ))}
    </div>
  );
}

function StatusBadge({ status }) {
  const col = COLUMNS.find((c) => c.id === status) || COLUMNS[0];
  return (
    <span
      className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-medium border whitespace-nowrap"
      style={{
        color: col.color,
        borderColor: 'var(--border-hairline)',
        backgroundColor: 'var(--bg-elevated)',
      }}
    >
      <span
        className={`w-1.5 h-1.5 rounded-full ${status === 'running' ? 'animate-pulse' : ''}`}
        style={{ backgroundColor: col.dot }}
      />
      {col.label}
    </span>
  );
}

// --- Main Application ---
export default function App() {
  const [darkMode, setDarkMode] = useState(true);
  const [view, setView] = useState('board'); // board | list | approvals | live | settings
  const [activeRepo, setActiveRepo] = useState('all');
  const [repoOpen, setRepoOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false); // mobile drawer
  const [autoRun, setAutoRun] = useState(true);
  const [searchQuery, setSearchQuery] = useState('');
  const [quickFilter, setQuickFilter] = useState('all'); // all | active | needs_you | blocked
  const [tasks, setTasks] = useState(INITIAL_TASKS);
  const [resolvedApprovals, setResolvedApprovals] = useState([]);
  const [selectedTaskId, setSelectedTaskId] = useState(null);
  const [selectedInboxId, setSelectedInboxId] = useState('CLB-104');
  const [newTaskOpen, setNewTaskOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [cmdQuery, setCmdQuery] = useState('');
  const [toasts, setToasts] = useState([]);
  const [dragTaskId, setDragTaskId] = useState(null);
  const [dragOverCol, setDragOverCol] = useState(null);
  const [selectedIds, setSelectedIds] = useState([]);
  const [sortConfig, setSortConfig] = useState({ key: 'id', dir: 'asc' });

  // Settings / Guardrails state
  const [settings, setSettings] = useState({
    maxConcurrent: 4,
    dailyBudgetCap: 50.0,
    perTaskBudget: 2.0,
    permissionMode: 'auto',
    autoCompactWindow: 75,
    denyRules: ['Edit(/.env)', 'Edit(/.env.*)', 'Edit(infra/prod/**)', 'Bash(rm -rf *)'],
    hooks: {
      preToolSecretGuard: true,
      postToolAutoFormat: true,
      stopTestGate: true,
      desktopNotifications: true,
    },
  });
  const [newDenyRule, setNewDenyRule] = useState('');
  const [copiedJson, setCopiedJson] = useState(false);

  const pushToast = useCallback((message, tone = 'info') => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev.slice(-3), { id, message, tone }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 3400);
  }, []);

  // Keyboard shortcut Cmd/Ctrl + K
  useEffect(() => {
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCmdOpen((v) => !v);
        setCmdQuery('');
      } else if (e.key === 'Escape') {
        setCmdOpen(false);
        setNewTaskOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Live simulation interval when Auto-Run is enabled
  useEffect(() => {
    if (!autoRun) return;
    const timer = setInterval(() => {
      setTasks((prev) =>
        prev.map((t) => {
          if (t.status !== 'running' && t.status !== 'planning') return t;
          const bumpCost = t.status === 'running' ? 0.008 : 0.004;
          const bumpCtx = t.contextPct < 92 ? (Math.random() > 0.65 ? 1 : 0) : 0;
          const addTrace = Math.random() > 0.82;
          let nextTrace = t.trace;
          let nextStep = t.currentStep;
          if (addTrace) {
            const sample = SIM_STEPS[Math.floor(Math.random() * SIM_STEPS.length)];
            nextStep = `${sample.tool}: ${sample.args}`;
            nextTrace = [
              ...t.trace.slice(-18),
              {
                id: `sim-${Date.now()}-${Math.random()}`,
                time: nowTime(),
                type: sample.type,
                tool: sample.tool,
                args: sample.args,
                output: sample.output,
                duration: `${Math.floor(40 + Math.random() * 800)}ms`,
                status: 'ok',
              },
            ];
          }
          return {
            ...t,
            runtimeSec: t.runtimeSec + 2,
            cost: Number((t.cost + bumpCost).toFixed(3)),
            contextPct: Math.min(96, t.contextPct + bumpCtx),
            currentStep: nextStep,
            trace: nextTrace,
          };
        })
      );
    }, 2000);
    return () => clearInterval(timer);
  }, [autoRun]);

  // Derived collections
  const repoTasks = useMemo(
    () => (activeRepo === 'all' ? tasks : tasks.filter((t) => t.repo === activeRepo)),
    [tasks, activeRepo]
  );

  const filteredTasks = useMemo(() => {
    return repoTasks.filter((t) => {
      const q = searchQuery.trim().toLowerCase();
      if (q) {
        const hit =
          t.id.toLowerCase().includes(q) ||
          t.title.toLowerCase().includes(q) ||
          t.branch.toLowerCase().includes(q) ||
          t.agent.toLowerCase().includes(q);
        if (!hit) return false;
      }
      if (quickFilter === 'active') return t.status === 'running' || t.status === 'planning';
      if (quickFilter === 'needs_you') return t.status === 'needs_you';
      if (quickFilter === 'blocked') return t.blockedBy && t.blockedBy.length > 0;
      return true;
    });
  }, [repoTasks, searchQuery, quickFilter]);

  const counts = useMemo(() => {
    const running = repoTasks.filter((t) => t.status === 'running').length;
    const planning = repoTasks.filter((t) => t.status === 'planning').length;
    const needsYou = repoTasks.filter((t) => t.status === 'needs_you').length;
    const backlog = repoTasks.filter((t) => t.status === 'backlog').length;
    const totalSpend = 12.64 + tasks.reduce((acc, t) => acc + t.cost, 0);
    return { running, planning, needsYou, backlog, active: running + planning, totalSpend };
  }, [repoTasks, tasks]);

  const pendingApprovals = useMemo(
    () => tasks.filter((t) => t.status === 'needs_you'),
    [tasks]
  );

  const selectedTask = useMemo(
    () => tasks.find((t) => t.id === selectedTaskId) || null,
    [tasks, selectedTaskId]
  );

  // Mutations
  const moveTask = useCallback(
    (taskId, targetStatus) => {
      setTasks((prev) =>
        prev.map((t) => {
          if (t.id !== taskId) return t;
          const isDone = targetStatus === 'done';
          return {
            ...t,
            status: targetStatus,
            worktree: isDone ? 'cleaned up' : t.worktree === 'cleaned up' ? `.claude/worktrees/${t.id.toLowerCase()}` : t.worktree,
            currentStep:
              targetStatus === 'running'
                ? 'Executing in isolated worktree'
                : targetStatus === 'planning'
                ? 'Exploring codebase (read-only)'
                : targetStatus === 'done'
                ? `Merged PR #${t.prNumber || 420} · Worktree cleaned`
                : t.currentStep,
          };
        })
      );
      const colLabel = COLUMNS.find((c) => c.id === targetStatus)?.label || targetStatus;
      pushToast(
        targetStatus === 'running'
          ? `Dispatched ${taskId} to isolated worktree`
          : targetStatus === 'done'
          ? `Merged ${taskId} & removed worktree`
          : `Moved ${taskId} to ${colLabel}`,
        targetStatus === 'done' ? 'success' : 'info'
      );
    },
    [pushToast]
  );

  const resolveGate = useCallback(
    (taskId, decision, note = '') => {
      const target = tasks.find((t) => t.id === taskId);
      if (!target) return;
      const isDeny = decision === 'deny';
      setTasks((prev) =>
        prev.map((t) => {
          if (t.id !== taskId) return t;
          const nextStatus = isDeny ? 'running' : 'running';
          return {
            ...t,
            status: nextStatus,
            currentStep: isDeny ? 'Adjusting plan from feedback' : 'Approved · Resuming execution',
            gateReason: undefined,
            trace: [
              ...t.trace,
              {
                id: `gate-${Date.now()}`,
                time: nowTime(),
                type: isDeny ? 'PermissionDenied' : 'PermissionApproved',
                tool: 'HumanGate',
                args: decision === 'remember' ? 'Approve & remember rule' : isDeny ? `Denied: ${note || 'revise approach'}` : 'Approved once',
                output: isDeny ? 'Agent notified to adapt approach.' : 'Resumed isolated worktree session.',
                duration: '—',
                status: isDeny ? 'warn' : 'ok',
              },
            ],
          };
        })
      );
      setResolvedApprovals((prev) => [
        { id: target.id, title: target.title, decision, note, time: nowTime() },
        ...prev.slice(0, 6),
      ]);
      if (decision === 'remember' && target.gateArgs?.path) {
        setSettings((s) => ({
          ...s,
          denyRules: s.denyRules.filter((r) => !r.includes(target.gateArgs.path)),
        }));
      }
      pushToast(
        isDeny ? `Sent feedback to ${taskId} — agent adapting` : `Approved ${taskId} — resumed in worktree`,
        isDeny ? 'warn' : 'success'
      );
    },
    [tasks, pushToast]
  );

  const addSteerMessage = useCallback((taskId, text) => {
    if (!text.trim()) return;
    setTasks((prev) =>
      prev.map((t) =>
        t.id === taskId
          ? {
              ...t,
              trace: [
                ...t.trace,
                {
                  id: `steer-${Date.now()}`,
                  time: nowTime(),
                  type: 'UserSteer',
                  tool: 'Instruction',
                  args: text.trim(),
                  output: 'Injected into active agent context window',
                  duration: '—',
                  status: 'indigo',
                },
              ],
            }
          : t
      )
    );
    pushToast(`Sent mid-session instruction to ${taskId}`, 'info');
  }, [pushToast]);

  const toggleAcceptance = useCallback((taskId, accId) => {
    setTasks((prev) =>
      prev.map((t) =>
        t.id === taskId
          ? { ...t, acceptance: t.acceptance.map((a) => (a.id === accId ? { ...a, done: !a.done } : a)) }
          : t
      )
    );
  }, []);

  const addAcceptance = useCallback((taskId, text) => {
    if (!text.trim()) return;
    setTasks((prev) =>
      prev.map((t) =>
        t.id === taskId
          ? { ...t, acceptance: [...t.acceptance, { id: `a-${Date.now()}`, text: text.trim(), done: false }] }
          : t
      )
    );
  }, []);

  const createTask = (payload) => {
    const num = 114 + tasks.length;
    const id = `CLB-${num}`;
    const slug = payload.title.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 22);
    const activeCount = tasks.filter((t) => t.status === 'running' || t.status === 'planning').length;
    const startStatus = payload.autoStart && activeCount < settings.maxConcurrent
      ? payload.permissionMode === 'plan' ? 'planning' : 'running'
      : 'backlog';
    const newTask = {
      id,
      repo: payload.repo,
      title: payload.title,
      status: startStatus,
      priority: payload.priority,
      agent: payload.agent,
      permissionMode: payload.permissionMode,
      branch: `agent/${id.toLowerCase()}-${slug}`,
      worktree: payload.isolated ? `.claude/worktrees/${id.toLowerCase()}` : 'repo-root',
      isolated: payload.isolated,
      blockedBy: payload.blockedBy ? [payload.blockedBy] : [],
      currentStep: startStatus === 'backlog' ? 'Queued · Ready' : 'Initializing worktree session...',
      contextPct: startStatus === 'backlog' ? 0 : 8,
      runtimeSec: 0,
      cost: 0,
      budget: Number(payload.budget) || 2.0,
      checks: 'pending',
      prNumber: null,
      prompt: payload.prompt || payload.title,
      acceptance: [{ id: 'a1', text: 'All tests & lint hooks pass before PR', done: false }],
      contextFiles: ['CLAUDE.md'],
      trace: startStatus === 'backlog' ? [] : [
        { id: `init-${Date.now()}`, time: nowTime(), type: 'SessionStart', tool: 'Worktree', args: payload.isolated ? `git worktree add .claude/worktrees/${id.toLowerCase()}` : 'local', output: 'Isolated environment ready', duration: '190ms', status: 'ok' },
      ],
      hooks: [
        { phase: 'SessionStart', name: 'load-claude-md', status: startStatus === 'backlog' ? 'skipped' : 'pass', ms: 30, matcher: '*' },
        { phase: 'PreToolUse', name: 'secret-guard', status: 'skipped', ms: 0, matcher: 'Edit|Write' },
        { phase: 'PostToolUse', name: 'auto-format', status: 'skipped', ms: 0, matcher: 'Edit' },
        { phase: 'Stop', name: 'test-quality-gate', status: 'skipped', ms: 0, matcher: 'onFinish' },
      ],
      mcpCalls: [],
    };
    setTasks((prev) => [newTask, ...prev]);
    setNewTaskOpen(false);
    pushToast(
      startStatus === 'backlog'
        ? `Added ${id} to Backlog`
        : `Dispatched ${id} directly to ${startStatus === 'planning' ? 'Plan Mode' : 'isolated worktree'}`,
      'success'
    );
  };

  const themeVars = getThemeVars(darkMode);
  const spendPct = Math.min(100, (counts.totalSpend / settings.dailyBudgetCap) * 100);
  const viewTitleMap = {
    board: 'Autonomous Board',
    list: 'Task List',
    approvals: 'Approvals Inbox',
    live: 'Live Runs',
    settings: 'Guardrails & Settings',
  };

  return (
    <div
      style={{
        ...themeVars,
        backgroundColor: 'var(--bg-canvas)',
        color: 'var(--text-primary)',
        fontFamily: "'Inter', -apple-system, BlinkMacSystemFont, sans-serif",
      }}
      className="h-screen w-full flex overflow-hidden text-[13px] antialiased transition-colors duration-200"
    >
      {/* Inline font import & subtle scrollbars */}
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap');
        .font-mono-code { font-family: 'JetBrains Mono', ui-monospace, SFMono-Regular, monospace; }
        ::-webkit-scrollbar { width: 6px; height: 6px; }
        ::-webkit-scrollbar-track { background: transparent; }
        ::-webkit-scrollbar-thumb { background: var(--border-strong); border-radius: 999px; }
        ::-webkit-scrollbar-thumb:hover { background: var(--text-muted); }
      `}</style>

      {/* Mobile Sidebar Backdrop */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 bg-black/60 z-30 md:hidden"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* Left Sidebar */}
      <aside
        style={{
          backgroundColor: 'var(--bg-surface)',
          borderColor: 'var(--border-hairline)',
        }}
        className={`fixed md:static inset-y-0 left-0 z-40 w-[240px] shrink-0 border-r flex flex-col justify-between transition-transform duration-200 ${
          sidebarOpen ? 'translate-x-0' : '-translate-x-full md:translate-x-0'
        }`}
      >
        <div className="flex flex-col gap-3 p-3">
          {/* Brand Header */}
          <div className="flex items-center justify-between px-1.5 pt-0.5">
            <div className="flex items-center gap-2.5">
              <div
                style={{ backgroundColor: 'var(--accent-brand-soft)', borderColor: 'var(--accent-brand)' }}
                className="w-7 h-7 rounded-lg border flex items-center justify-center"
              >
                <Zap className="w-4 h-4" style={{ color: 'var(--accent-brand)' }} />
              </div>
              <div className="leading-none">
                <div className="font-semibold text-[13.5px] tracking-tight">claude-backlog</div>
                <div className="text-[10.5px] font-mono-code mt-0.5" style={{ color: 'var(--text-muted)' }}>
                  orchestrator v1.4
                </div>
              </div>
            </div>
            <button
              className="md:hidden p-1 rounded hover:opacity-80"
              onClick={() => setSidebarOpen(false)}
              style={{ color: 'var(--text-secondary)' }}
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* Repo Switcher */}
          <div className="relative">
            <button
              onClick={() => setRepoOpen((v) => !v)}
              style={{
                backgroundColor: 'var(--bg-card)',
                borderColor: 'var(--border-hairline)',
              }}
              className="w-full flex items-center justify-between px-2.5 py-2 rounded-lg border text-left hover:opacity-95 transition"
            >
              <div className="flex items-center gap-2 min-w-0">
                <FolderGit2 className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--text-secondary)' }} />
                <span className="truncate font-medium text-[12px] font-mono-code">
                  {REPOS.find((r) => r.id === activeRepo)?.name}
                </span>
              </div>
              <ChevronDown className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            </button>
            {repoOpen && (
              <div
                style={{
                  backgroundColor: 'var(--bg-elevated)',
                  borderColor: 'var(--border-strong)',
                }}
                className="absolute left-0 right-0 mt-1 rounded-lg border shadow-xl z-50 py-1 overflow-hidden"
              >
                {REPOS.map((r) => (
                  <button
                    key={r.id}
                    onClick={() => {
                      setActiveRepo(r.id);
                      setRepoOpen(false);
                    }}
                    className="w-full flex items-center justify-between px-2.5 py-1.5 text-[12px] font-mono-code hover:opacity-85 transition"
                    style={{
                      backgroundColor: activeRepo === r.id ? 'var(--accent-brand-soft)' : 'transparent',
                      color: activeRepo === r.id ? 'var(--accent-brand)' : 'var(--text-primary)',
                    }}
                  >
                    <span className="truncate">{r.name}</span>
                    {activeRepo === r.id && <Check className="w-3 h-3" />}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Primary Navigation */}
          <nav className="flex flex-col gap-0.5 mt-1">
            {[
              { id: 'board', label: 'Board', icon: LayoutGrid },
              { id: 'list', label: 'List', icon: List },
              { id: 'approvals', label: 'Approvals Inbox', icon: Inbox, badge: pendingApprovals.length },
              { id: 'live', label: 'Live Runs', icon: Terminal, dot: counts.active > 0 },
              { id: 'settings', label: 'Guardrails & Settings', icon: Shield },
            ].map((item) => {
              const Icon = item.icon;
              const active = view === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => {
                    setView(item.id);
                    setSidebarOpen(false);
                  }}
                  style={{
                    backgroundColor: active ? 'var(--bg-elevated)' : 'transparent',
                    color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                    borderColor: active ? 'var(--border-hairline)' : 'transparent',
                  }}
                  className="w-full flex items-center justify-between px-2.5 py-2 rounded-lg border text-[12.5px] font-medium transition hover:opacity-95"
                >
                  <div className="flex items-center gap-2.5">
                    <Icon className="w-4 h-4" style={{ color: active ? 'var(--accent-brand)' : 'var(--text-secondary)' }} />
                    <span>{item.label}</span>
                  </div>
                  {item.badge > 0 && (
                    <span
                      style={{
                        backgroundColor: 'var(--accent-amber-soft)',
                        color: 'var(--accent-amber)',
                      }}
                      className="px-1.5 py-0.5 rounded-full text-[10.5px] font-mono-code font-semibold leading-none"
                    >
                      {item.badge}
                    </span>
                  )}
                  {item.dot && !item.badge && (
                    <span
                      className={`w-1.5 h-1.5 rounded-full ${autoRun ? 'animate-pulse' : ''}`}
                      style={{ backgroundColor: 'var(--accent-brand)' }}
                    />
                  )}
                </button>
              );
            })}
          </nav>
        </div>

        {/* Bottom Status Footer */}
        <div
          className="p-3 border-t flex flex-col gap-2.5"
          style={{ borderColor: 'var(--border-hairline)' }}
        >
          {/* Worker Slots */}
          <div
            className="p-2.5 rounded-lg border flex flex-col gap-2"
            style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
          >
            <div className="flex items-center justify-between text-[11px]">
              <span style={{ color: 'var(--text-secondary)' }}>Worktree slots</span>
              <span className="font-mono-code font-medium">
                {counts.running} / {settings.maxConcurrent} active
              </span>
            </div>
            <div className="flex gap-1">
              {Array.from({ length: settings.maxConcurrent }).map((_, i) => (
                <div
                  key={i}
                  className="h-1.5 flex-1 rounded-full transition-colors"
                  style={{
                    backgroundColor:
                      i < counts.running
                        ? 'var(--accent-brand)'
                        : i < counts.running + counts.planning
                        ? 'var(--accent-indigo)'
                        : 'var(--border-hairline)',
                  }}
                />
              ))}
            </div>

            <div className="flex items-center justify-between text-[11px] pt-1">
              <span style={{ color: 'var(--text-secondary)' }}>Daily spend</span>
              <span className="font-mono-code font-medium">
                ${counts.totalSpend.toFixed(2)} / ${settings.dailyBudgetCap.toFixed(0)}
              </span>
            </div>
            <div className="h-1.5 w-full rounded-full overflow-hidden" style={{ backgroundColor: 'var(--border-hairline)' }}>
              <div
                className="h-full rounded-full transition-all"
                style={{
                  width: `${spendPct}%`,
                  backgroundColor: spendPct > 80 ? 'var(--accent-amber)' : 'var(--accent-emerald)',
                }}
              />
            </div>
          </div>

          <div className="flex items-center justify-between gap-2">
            <button
              onClick={() => setDarkMode((d) => !d)}
              style={{
                backgroundColor: 'var(--bg-card)',
                borderColor: 'var(--border-hairline)',
                color: 'var(--text-secondary)',
              }}
              className="flex-1 flex items-center justify-center gap-1.5 py-1.5 rounded-lg border text-[11.5px] font-medium hover:opacity-90 transition"
            >
              {darkMode ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
              {darkMode ? 'Light' : 'Dark'}
            </button>
            <button
              onClick={() => {
                setCmdOpen(true);
                setCmdQuery('');
              }}
              style={{
                backgroundColor: 'var(--bg-card)',
                borderColor: 'var(--border-hairline)',
                color: 'var(--text-secondary)',
              }}
              className="flex items-center justify-center gap-1 px-2.5 py-1.5 rounded-lg border text-[11px] font-mono-code hover:opacity-90 transition"
            >
              <Command className="w-3 h-3" />K
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        {/* Top Command Header */}
        <header
          style={{
            backgroundColor: 'var(--bg-surface)',
            borderColor: 'var(--border-hairline)',
          }}
          className="h-14 shrink-0 border-b px-4 flex items-center justify-between gap-3"
        >
          <div className="flex items-center gap-3 min-w-0">
            <button
              className="md:hidden p-1.5 rounded-lg border"
              style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
              onClick={() => setSidebarOpen(true)}
            >
              <Menu className="w-4 h-4" />
            </button>
            <h1 className="font-semibold text-[15px] tracking-tight whitespace-nowrap">
              {viewTitleMap[view]}
            </h1>
            <div className="hidden lg:flex items-center gap-1.5">
              <span
                className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-mono-code border"
                style={{
                  borderColor: 'var(--border-hairline)',
                  backgroundColor: 'var(--accent-brand-soft)',
                  color: 'var(--accent-brand)',
                }}
              >
                <span className={`w-1.5 h-1.5 rounded-full ${autoRun ? 'animate-pulse' : ''}`} style={{ backgroundColor: 'var(--accent-brand)' }} />
                {counts.running} running
              </span>
              {counts.needsYou > 0 && (
                <button
                  onClick={() => setView('approvals')}
                  className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-mono-code border hover:opacity-85"
                  style={{
                    borderColor: 'var(--border-hairline)',
                    backgroundColor: 'var(--accent-amber-soft)',
                    color: 'var(--accent-amber)',
                  }}
                >
                  <AlertTriangle className="w-3 h-3" />
                  {counts.needsYou} waiting
                </button>
              )}
              <span
                className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-mono-code border"
                style={{
                  borderColor: 'var(--border-hairline)',
                  backgroundColor: 'var(--bg-elevated)',
                  color: 'var(--text-secondary)',
                }}
              >
                {counts.backlog} queued
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {/* Search */}
            <div className="hidden sm:flex items-center relative">
              <Search className="w-3.5 h-3.5 absolute left-2.5" style={{ color: 'var(--text-muted)' }} />
              <input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search ID, title, branch..."
                style={{
                  backgroundColor: 'var(--bg-card)',
                  borderColor: 'var(--border-hairline)',
                  color: 'var(--text-primary)',
                }}
                className="w-44 lg:w-56 pl-8 pr-3 py-1.5 rounded-lg border text-[12px] focus:outline-none"
              />
            </div>

            {/* Auto-Run Toggle */}
            <button
              onClick={() => {
                setAutoRun((v) => !v);
                pushToast(!autoRun ? 'Auto-Run resumed — dispatching active agents' : 'Auto-Run paused — live agents frozen', 'info');
              }}
              style={{
                backgroundColor: autoRun ? 'var(--accent-emerald-soft)' : 'var(--bg-card)',
                borderColor: autoRun ? 'var(--accent-emerald)' : 'var(--border-hairline)',
                color: autoRun ? 'var(--accent-emerald)' : 'var(--text-secondary)',
              }}
              className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-[12px] font-medium whitespace-nowrap hover:opacity-90 transition"
            >
              {autoRun ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
              <span className="hidden sm:inline">{autoRun ? 'Auto-Run' : 'Paused'}</span>
            </button>

            {/* + New Task CTA */}
            <button
              onClick={() => setNewTaskOpen(true)}
              style={{ backgroundColor: 'var(--accent-brand)', color: '#fff' }}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[12px] font-medium whitespace-nowrap hover:opacity-90 transition shadow-sm"
            >
              <Plus className="w-3.5 h-3.5" />
              New Task
            </button>
          </div>
        </header>

        {/* Secondary Filter Strip (for Board & List) */}
        {(view === 'board' || view === 'list') && (
          <div
            style={{ borderColor: 'var(--border-hairline)', backgroundColor: 'var(--bg-canvas)' }}
            className="px-4 py-2 border-b flex items-center justify-between gap-3 overflow-x-auto shrink-0"
          >
            <div className="flex items-center gap-1.5">
              {[
                { id: 'all', label: 'All' },
                { id: 'active', label: 'Active Only' },
                { id: 'needs_you', label: `Needs You (${counts.needsYou})` },
                { id: 'blocked', label: 'Blocked' },
              ].map((chip) => (
                <button
                  key={chip.id}
                  onClick={() => setQuickFilter(chip.id)}
                  style={{
                    backgroundColor: quickFilter === chip.id ? 'var(--bg-elevated)' : 'transparent',
                    borderColor: quickFilter === chip.id ? 'var(--border-strong)' : 'var(--border-hairline)',
                    color: quickFilter === chip.id ? 'var(--text-primary)' : 'var(--text-secondary)',
                  }}
                  className="px-2.5 py-1 rounded-md border text-[11.5px] font-medium whitespace-nowrap transition"
                >
                  {chip.label}
                </button>
              ))}
            </div>
            <div className="hidden md:flex items-center gap-2 text-[11px] font-mono-code" style={{ color: 'var(--text-muted)' }}>
              <span>Drag cards across columns to dispatch / pause</span>
            </div>
          </div>
        )}

        {/* Active View Body */}
        <main className="flex-1 overflow-auto">
          {view === 'board' && (
            <BoardView
              tasks={filteredTasks}
              dragTaskId={dragTaskId}
              dragOverCol={dragOverCol}
              setDragTaskId={setDragTaskId}
              setDragOverCol={setDragOverCol}
              onDropTask={moveTask}
              onSelectTask={setSelectedTaskId}
              autoRun={autoRun}
            />
          )}
          {view === 'list' && (
            <ListView
              tasks={filteredTasks}
              selectedIds={selectedIds}
              setSelectedIds={setSelectedIds}
              sortConfig={sortConfig}
              setSortConfig={setSortConfig}
              onSelectTask={setSelectedTaskId}
              onMoveTask={moveTask}
              onBatchMove={(ids, status) => {
                ids.forEach((id) => moveTask(id, status));
                setSelectedIds([]);
              }}
            />
          )}
          {view === 'approvals' && (
            <ApprovalsView
              pending={pendingApprovals}
              resolved={resolvedApprovals}
              selectedId={selectedInboxId}
              setSelectedId={setSelectedInboxId}
              onResolve={resolveGate}
              onInspect={setSelectedTaskId}
            />
          )}
          {view === 'live' && (
            <LiveRunsView
              tasks={repoTasks}
              maxSlots={settings.maxConcurrent}
              autoCompactWindow={settings.autoCompactWindow}
              autoRun={autoRun}
              onPauseTask={(id) => moveTask(id, 'backlog')}
              onInspect={setSelectedTaskId}
              onDispatchNext={() => {
                const next = tasks.find((t) => t.status === 'backlog' && (!t.blockedBy || t.blockedBy.length === 0));
                if (next) moveTask(next.id, 'running');
                else pushToast('No unblocked tasks in Backlog', 'warn');
              }}
            />
          )}
          {view === 'settings' && (
            <SettingsView
              settings={settings}
              setSettings={setSettings}
              newDenyRule={newDenyRule}
              setNewDenyRule={setNewDenyRule}
              copiedJson={copiedJson}
              onCopyJson={() => {
                setCopiedJson(true);
                pushToast('Copied .claude/settings.json to clipboard', 'success');
                setTimeout(() => setCopiedJson(false), 2000);
              }}
            />
          )}
        </main>
      </div>

      {/* Slide-Over Task Inspector Drawer */}
      {selectedTask && (
        <TaskInspectorDrawer
          task={selectedTask}
          onClose={() => setSelectedTaskId(null)}
          onMoveTask={moveTask}
          onResolveGate={resolveGate}
          onSteer={addSteerMessage}
          onToggleAcc={toggleAcceptance}
          onAddAcc={addAcceptance}
          pushToast={pushToast}
        />
      )}

      {/* New Task Modal */}
      {newTaskOpen && (
        <NewTaskModal
          tasks={tasks}
          activeRepo={activeRepo === 'all' ? 'acme/api-server' : activeRepo}
          defaultBudget={settings.perTaskBudget}
          onClose={() => setNewTaskOpen(false)}
          onCreate={createTask}
        />
      )}

      {/* Command Palette */}
      {cmdOpen && (
        <CommandPaletteModal
          query={cmdQuery}
          setQuery={setCmdQuery}
          tasks={tasks}
          autoRun={autoRun}
          pendingTop={pendingApprovals[0]}
          onClose={() => setCmdOpen(false)}
          onJumpView={(v) => { setView(v); setCmdOpen(false); }}
          onToggleAuto={() => { setAutoRun((a) => !a); setCmdOpen(false); }}
          onNewTask={() => { setCmdOpen(false); setNewTaskOpen(true); }}
          onSelectTask={(id) => { setSelectedTaskId(id); setCmdOpen(false); }}
          onApproveTop={() => {
            if (pendingApprovals[0]) resolveGate(pendingApprovals[0].id, 'approve');
            setCmdOpen(false);
          }}
        />
      )}

      {/* Toast Stack */}
      <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 pointer-events-none">
        {toasts.map((t) => (
          <div
            key={t.id}
            style={{
              backgroundColor: 'var(--bg-elevated)',
              borderColor:
                t.tone === 'success'
                  ? 'var(--accent-emerald)'
                  : t.tone === 'warn'
                  ? 'var(--accent-amber)'
                  : 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
            className="pointer-events-auto flex items-center gap-2 px-3.5 py-2.5 rounded-lg border shadow-2xl text-[12px] font-medium"
          >
            {t.tone === 'success' ? (
              <CheckCircle2 className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--accent-emerald)' }} />
            ) : t.tone === 'warn' ? (
              <AlertTriangle className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--accent-amber)' }} />
            ) : (
              <Sparkles className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--accent-brand)' }} />
            )}
            <span>{t.message}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// --- Board View ---
function BoardView({ tasks, dragTaskId, dragOverCol, setDragTaskId, setDragOverCol, onDropTask, onSelectTask, autoRun }) {
  return (
    <div className="h-full flex gap-3 p-4 overflow-x-auto items-start">
      {COLUMNS.map((col) => {
        const colTasks = tasks.filter((t) => t.status === col.id);
        const isOver = dragOverCol === col.id;
        return (
          <div
            key={col.id}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOverCol(col.id);
            }}
            onDragLeave={() => setDragOverCol(null)}
            onDrop={(e) => {
              e.preventDefault();
              if (dragTaskId) onDropTask(dragTaskId, col.id);
              setDragTaskId(null);
              setDragOverCol(null);
            }}
            style={{
              backgroundColor: isOver ? 'var(--bg-elevated)' : 'var(--bg-surface)',
              borderColor: isOver ? col.dot : col.id === 'needs_you' && colTasks.length > 0 ? 'rgba(245,158,11,0.35)' : 'var(--border-hairline)',
            }}
            className="w-[292px] shrink-0 rounded-xl border flex flex-col max-h-full transition-colors"
          >
            <div className="px-3 py-2.5 flex items-center justify-between border-b" style={{ borderColor: 'var(--border-hairline)' }}>
              <div className="flex items-center gap-2">
                <span className="w-2 h-2 rounded-full" style={{ backgroundColor: col.dot }} />
                <span className="font-semibold text-[12.5px]" style={{ color: col.color }}>
                  {col.label}
                </span>
              </div>
              <span
                className="px-1.5 py-0.5 rounded text-[11px] font-mono-code"
                style={{ backgroundColor: 'var(--bg-elevated)', color: 'var(--text-secondary)' }}
              >
                {colTasks.length}
              </span>
            </div>

            <div className="p-2 flex flex-col gap-2 overflow-y-auto">
              {colTasks.map((task) => (
                <div
                  key={task.id}
                  draggable
                  onDragStart={() => setDragTaskId(task.id)}
                  onDragEnd={() => {
                    setDragTaskId(null);
                    setDragOverCol(null);
                  }}
                  onClick={() => onSelectTask(task.id)}
                  style={{
                    backgroundColor: 'var(--bg-card)',
                    borderColor:
                      task.status === 'needs_you'
                        ? 'rgba(245, 158, 11, 0.45)'
                        : 'var(--border-hairline)',
                  }}
                  className="p-3 rounded-lg border cursor-pointer hover:translate-y-[-1px] transition-all flex flex-col gap-2 shadow-sm"
                >
                  {/* Top Row: ID + Priority + Mode */}
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <PriorityBars priority={task.priority} />
                      <span className="font-mono-code text-[11px] font-medium" style={{ color: 'var(--text-secondary)' }}>
                        {task.id}
                      </span>
                    </div>
                    <span
                      className="px-1.5 py-0.5 rounded text-[10px] font-mono-code uppercase tracking-wide border"
                      style={{
                        borderColor: 'var(--border-hairline)',
                        color: 'var(--text-muted)',
                        backgroundColor: 'var(--bg-elevated)',
                      }}
                    >
                      {task.permissionMode}
                    </span>
                  </div>

                  {/* Title */}
                  <div className="font-medium text-[12.5px] leading-snug line-clamp-2">
                    {task.title}
                  </div>

                  {/* Status-specific Callout */}
                  {task.blockedBy && task.blockedBy.length > 0 && task.status === 'backlog' && (
                    <div
                      className="flex items-center gap-1.5 px-2 py-1 rounded text-[11px] font-mono-code"
                      style={{ backgroundColor: 'var(--bg-elevated)', color: 'var(--text-muted)' }}
                    >
                      <Lock className="w-3 h-3 shrink-0" />
                      Blocked by {task.blockedBy.join(', ')}
                    </div>
                  )}

                  {task.status === 'running' && (
                    <div
                      className="flex items-center gap-1.5 px-2 py-1 rounded text-[11px] font-mono-code truncate"
                      style={{ backgroundColor: 'var(--accent-brand-soft)', color: 'var(--accent-brand)' }}
                    >
                      <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${autoRun ? 'animate-pulse' : ''}`} style={{ backgroundColor: 'var(--accent-brand)' }} />
                      <span className="truncate">{task.currentStep}</span>
                    </div>
                  )}

                  {task.status === 'needs_you' && (
                    <div
                      className="flex items-center gap-1.5 px-2 py-1 rounded text-[11px] font-mono-code truncate"
                      style={{ backgroundColor: 'var(--accent-amber-soft)', color: 'var(--accent-amber)' }}
                    >
                      <AlertTriangle className="w-3 h-3 shrink-0" />
                      <span className="truncate">{task.gateReason || 'Approval needed'}</span>
                    </div>
                  )}

                  {task.status === 'review' && task.prNumber && (
                    <div
                      className="flex items-center justify-between px-2 py-1 rounded text-[11px] font-mono-code"
                      style={{ backgroundColor: 'var(--accent-emerald-soft)', color: 'var(--accent-emerald)' }}
                    >
                      <span className="flex items-center gap-1">
                        <GitPullRequest className="w-3 h-3" /> PR #{task.prNumber}
                      </span>
                      <span>checks pass</span>
                    </div>
                  )}

                  {/* Context Window Bar */}
                  {task.contextPct > 0 && (
                    <div className="flex items-center gap-2">
                      <div className="flex-1 h-1 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--border-hairline)' }}>
                        <div
                          className="h-full rounded-full transition-all"
                          style={{
                            width: `${task.contextPct}%`,
                            backgroundColor:
                              task.contextPct > 75
                                ? 'var(--accent-amber)'
                                : task.status === 'planning'
                                ? 'var(--accent-indigo)'
                                : 'var(--accent-brand)',
                          }}
                        />
                      </div>
                      <span className="font-mono-code text-[10px]" style={{ color: 'var(--text-muted)' }}>
                        {task.contextPct}% ctx
                      </span>
                    </div>
                  )}

                  {/* Footer Meta */}
                  <div className="flex items-center justify-between pt-1 border-t text-[10.5px] font-mono-code" style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}>
                    <span className="truncate">{task.agent}</span>
                    <span className="shrink-0">
                      {task.runtimeSec > 0 ? `${formatDuration(task.runtimeSec)} · ` : ''}${task.cost.toFixed(2)}
                    </span>
                  </div>
                </div>
              ))}
              {colTasks.length === 0 && (
                <div className="py-8 text-center text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                  Drop task here
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

// --- List View ---
function ListView({ tasks, selectedIds, setSelectedIds, sortConfig, setSortConfig, onSelectTask, onMoveTask, onBatchMove }) {
  const sorted = useMemo(() => {
    const arr = [...tasks];
    arr.sort((a, b) => {
      const { key, dir } = sortConfig;
      let valA = a[key];
      let valB = b[key];
      if (key === 'priority') {
        valA = PRIORITY_META[a.priority]?.rank || 0;
        valB = PRIORITY_META[b.priority]?.rank || 0;
      }
      if (valA < valB) return dir === 'asc' ? -1 : 1;
      if (valA > valB) return dir === 'asc' ? 1 : -1;
      return 0;
    });
    return arr;
  }, [tasks, sortConfig]);

  const toggleSort = (key) => {
    setSortConfig((prev) => ({
      key,
      dir: prev.key === key && prev.dir === 'asc' ? 'desc' : 'asc',
    }));
  };

  const allChecked = tasks.length > 0 && selectedIds.length === tasks.length;

  return (
    <div className="p-4 flex flex-col gap-3">
      {selectedIds.length > 0 && (
        <div
          style={{ backgroundColor: 'var(--bg-elevated)', borderColor: 'var(--border-strong)' }}
          className="px-3 py-2 rounded-lg border flex items-center justify-between gap-3 flex-wrap"
        >
          <span className="text-[12px] font-medium">{selectedIds.length} selected</span>
          <div className="flex items-center gap-2">
            <button
              onClick={() => onBatchMove(selectedIds, 'running')}
              className="px-2.5 py-1 rounded border text-[11.5px] font-medium"
              style={{ borderColor: 'var(--border-hairline)', color: 'var(--accent-brand)' }}
            >
              Run Selected
            </button>
            <button
              onClick={() => onBatchMove(selectedIds, 'backlog')}
              className="px-2.5 py-1 rounded border text-[11.5px] font-medium"
              style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
            >
              Pause / Backlog
            </button>
            <button
              onClick={() => setSelectedIds([])}
              className="text-[11.5px] px-2"
              style={{ color: 'var(--text-muted)' }}
            >
              Clear
            </button>
          </div>
        </div>
      )}

      <div
        className="rounded-xl border overflow-x-auto"
        style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-hairline)' }}
      >
        <table className="w-full text-left border-collapse min-w-[820px]">
          <thead>
            <tr className="border-b text-[11px] uppercase tracking-wider" style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-muted)' }}>
              <th className="p-3 w-10">
                <input
                  type="checkbox"
                  checked={allChecked}
                  onChange={() => setSelectedIds(allChecked ? [] : tasks.map((t) => t.id))}
                />
              </th>
              <th className="p-3 cursor-pointer" onClick={() => toggleSort('id')}>ID ↕</th>
              <th className="p-3">Title & Branch</th>
              <th className="p-3 cursor-pointer" onClick={() => toggleSort('status')}>Status ↕</th>
              <th className="p-3 cursor-pointer" onClick={() => toggleSort('priority')}>Pri ↕</th>
              <th className="p-3">Agent / Mode</th>
              <th className="p-3 cursor-pointer" onClick={() => toggleSort('contextPct')}>Ctx ↕</th>
              <th className="p-3 cursor-pointer" onClick={() => toggleSort('cost')}>Cost ↕</th>
              <th className="p-3 text-right">Action</th>
            </tr>
          </thead>
          <tbody>
            {sorted.map((t) => {
              const checked = selectedIds.includes(t.id);
              return (
                <tr
                  key={t.id}
                  onClick={() => onSelectTask(t.id)}
                  className="border-b last:border-b-0 cursor-pointer hover:opacity-95 transition"
                  style={{
                    borderColor: 'var(--border-hairline)',
                    backgroundColor: checked ? 'var(--accent-brand-soft)' : 'transparent',
                  }}
                >
                  <td className="p-3" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setSelectedIds((prev) =>
                          prev.includes(t.id) ? prev.filter((x) => x !== t.id) : [...prev, t.id]
                        )
                      }
                    />
                  </td>
                  <td className="p-3 font-mono-code text-[11.5px] font-medium whitespace-nowrap">{t.id}</td>
                  <td className="p-3">
                    <div className="font-medium text-[12.5px]">{t.title}</div>
                    <div className="font-mono-code text-[10.5px] flex items-center gap-1.5 mt-0.5" style={{ color: 'var(--text-muted)' }}>
                      <GitBranch className="w-3 h-3" /> {t.branch}
                    </div>
                  </td>
                  <td className="p-3"><StatusBadge status={t.status} /></td>
                  <td className="p-3"><PriorityBars priority={t.priority} /></td>
                  <td className="p-3 font-mono-code text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                    {t.agent} <span className="opacity-60">({t.permissionMode})</span>
                  </td>
                  <td className="p-3 font-mono-code text-[11px]">{t.contextPct}%</td>
                  <td className="p-3 font-mono-code text-[11px]">${t.cost.toFixed(2)}</td>
                  <td className="p-3 text-right" onClick={(e) => e.stopPropagation()}>
                    {t.status === 'needs_you' ? (
                      <button
                        onClick={() => onSelectTask(t.id)}
                        className="px-2.5 py-1 rounded text-[11px] font-medium"
                        style={{ backgroundColor: 'var(--accent-amber-soft)', color: 'var(--accent-amber)' }}
                      >
                        Review Gate
                      </button>
                    ) : t.status === 'backlog' ? (
                      <button
                        onClick={() => onMoveTask(t.id, 'running')}
                        className="px-2.5 py-1 rounded text-[11px] font-medium"
                        style={{ backgroundColor: 'var(--accent-brand-soft)', color: 'var(--accent-brand)' }}
                      >
                        Run
                      </button>
                    ) : t.status === 'review' ? (
                      <button
                        onClick={() => onMoveTask(t.id, 'done')}
                        className="px-2.5 py-1 rounded text-[11px] font-medium"
                        style={{ backgroundColor: 'var(--accent-emerald-soft)', color: 'var(--accent-emerald)' }}
                      >
                        Merge PR
                      </button>
                    ) : (
                      <button
                        onClick={() => onSelectTask(t.id)}
                        className="px-2.5 py-1 rounded text-[11px] font-medium border"
                        style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
                      >
                        Open
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// --- Approvals Inbox View ---
function ApprovalsView({ pending, resolved, selectedId, setSelectedId, onResolve, onInspect }) {
  const [denyNote, setDenyNote] = useState('');
  const [showDeny, setShowDeny] = useState(false);
  const current = pending.find((p) => p.id === selectedId) || pending[0] || null;

  return (
    <div className="h-full grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
      {/* Left Queue */}
      <div
        className="lg:col-span-4 border-r overflow-y-auto p-3 flex flex-col gap-3"
        style={{ borderColor: 'var(--border-hairline)', backgroundColor: 'var(--bg-surface)' }}
      >
        <div className="text-[11px] uppercase tracking-wider font-semibold px-1" style={{ color: 'var(--text-muted)' }}>
          Pending Gates ({pending.length})
        </div>
        {pending.length === 0 ? (
          <div className="p-6 text-center rounded-xl border" style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}>
            <CheckCircle2 className="w-6 h-6 mx-auto mb-2" style={{ color: 'var(--accent-emerald)' }} />
            All caught up! Zero agents waiting on you.
          </div>
        ) : (
          pending.map((item) => {
            const active = current?.id === item.id;
            return (
              <button
                key={item.id}
                onClick={() => { setSelectedId(item.id); setShowDeny(false); setDenyNote(''); }}
                style={{
                  backgroundColor: active ? 'var(--bg-elevated)' : 'var(--bg-card)',
                  borderColor: active ? 'var(--accent-amber)' : 'var(--border-hairline)',
                }}
                className="text-left p-3 rounded-xl border transition flex flex-col gap-1.5"
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono-code text-[11px] font-medium" style={{ color: 'var(--accent-amber)' }}>
                    {item.gateReason}
                  </span>
                  <span className="font-mono-code text-[10.5px]" style={{ color: 'var(--text-muted)' }}>
                    {item.id}
                  </span>
                </div>
                <div className="font-medium text-[12.5px] leading-snug">{item.title}</div>
                <div className="font-mono-code text-[10.5px] truncate" style={{ color: 'var(--text-secondary)' }}>
                  {item.gateSummary}
                </div>
              </button>
            );
          })
        )}

        {resolved.length > 0 && (
          <div className="mt-4 flex flex-col gap-2">
            <div className="text-[11px] uppercase tracking-wider font-semibold px-1" style={{ color: 'var(--text-muted)' }}>
              Recently Resolved
            </div>
            {resolved.map((r, i) => (
              <div
                key={`${r.id}-${i}`}
                className="p-2.5 rounded-lg border text-[11.5px] flex items-center justify-between"
                style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
              >
                <span className="truncate font-mono-code">{r.id} · {r.decision}</span>
                <span className="text-[10px] font-mono-code" style={{ color: 'var(--text-muted)' }}>{r.time}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Right Decision Card */}
      <div className="lg:col-span-8 p-6 overflow-y-auto">
        {!current ? (
          <div className="h-full flex items-center justify-center" style={{ color: 'var(--text-muted)' }}>
            Select a pending approval gate to review details.
          </div>
        ) : (
          <div
            className="max-w-3xl mx-auto rounded-2xl border p-6 flex flex-col gap-5 shadow-lg"
            style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <div className="flex items-center gap-2 mb-1.5">
                  <span
                    className="px-2 py-0.5 rounded-full text-[11px] font-mono-code font-medium"
                    style={{ backgroundColor: 'var(--accent-amber-soft)', color: 'var(--accent-amber)' }}
                  >
                    {current.gateReason}
                  </span>
                  <span className="font-mono-code text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                    {current.id} · {current.repo}
                  </span>
                </div>
                <h2 className="text-[18px] font-semibold tracking-tight">{current.title}</h2>
              </div>
              <button
                onClick={() => onInspect(current.id)}
                className="px-2.5 py-1.5 rounded-lg border text-[11.5px] font-medium shrink-0"
                style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
              >
                Full Inspector
              </button>
            </div>

            <p className="text-[13px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              {current.gateDetail}
            </p>

            {/* Tool Call Payload or Plan Checklist */}
            {current.gateArgs && (
              <div
                className="p-4 rounded-xl border font-mono-code text-[12px] flex flex-col gap-2"
                style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
              >
                <div className="flex items-center justify-between text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  <span>Tool: {current.gateArgs.tool}</span>
                  <span
                    className="uppercase font-semibold"
                    style={{
                      color: current.gateRisk === 'high' ? 'var(--accent-rose)' : 'var(--accent-amber)',
                    }}
                  >
                    Risk: {current.gateRisk || 'medium'}
                  </span>
                </div>
                <pre className="whitespace-pre-wrap break-all" style={{ color: 'var(--text-primary)' }}>
                  {current.gateArgs.command || current.gateArgs.diff}
                </pre>
                {current.gateArgs.target && (
                  <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                    Target: {current.gateArgs.target}
                  </div>
                )}
              </div>
            )}

            {current.gatePlan && (
              <div
                className="p-4 rounded-xl border flex flex-col gap-2.5"
                style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
              >
                <div className="text-[11px] font-mono-code uppercase" style={{ color: 'var(--accent-indigo)' }}>
                  Proposed Plan Checklist
                </div>
                {current.gatePlan.map((step, i) => (
                  <div key={i} className="flex items-start gap-2.5 text-[12.5px]">
                    <span className="font-mono-code text-[11px] mt-0.5" style={{ color: 'var(--accent-indigo)' }}>
                      0{i + 1}
                    </span>
                    <span>{step}</span>
                  </div>
                ))}
              </div>
            )}

            {/* Deny Feedback Input */}
            {showDeny && (
              <div className="flex flex-col gap-2">
                <textarea
                  value={denyNote}
                  onChange={(e) => setDenyNote(e.target.value)}
                  placeholder="Tell Claude Code what to change or why this action was denied..."
                  rows={3}
                  style={{
                    backgroundColor: 'var(--bg-canvas)',
                    borderColor: 'var(--border-strong)',
                    color: 'var(--text-primary)',
                  }}
                  className="w-full p-3 rounded-xl border text-[12.5px] focus:outline-none"
                />
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => {
                      onResolve(current.id, 'deny', denyNote);
                      setShowDeny(false);
                      setDenyNote('');
                    }}
                    className="px-3.5 py-2 rounded-lg text-[12px] font-medium text-white"
                    style={{ backgroundColor: 'var(--accent-rose)' }}
                  >
                    Confirm Deny & Send Feedback
                  </button>
                  <button
                    onClick={() => setShowDeny(false)}
                    className="px-3 py-2 text-[12px]"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}

            {/* Action Buttons */}
            {!showDeny && (
              <div className="flex items-center gap-2.5 flex-wrap pt-2 border-t" style={{ borderColor: 'var(--border-hairline)' }}>
                <button
                  onClick={() => onResolve(current.id, 'approve')}
                  style={{ backgroundColor: 'var(--accent-emerald)', color: '#fff' }}
                  className="px-4 py-2 rounded-lg text-[12.5px] font-medium flex items-center gap-1.5 hover:opacity-90"
                >
                  <CheckCircle2 className="w-4 h-4" /> Approve & Resume
                </button>
                <button
                  onClick={() => onResolve(current.id, 'remember')}
                  style={{
                    backgroundColor: 'var(--bg-elevated)',
                    borderColor: 'var(--border-strong)',
                    color: 'var(--text-primary)',
                  }}
                  className="px-3.5 py-2 rounded-lg border text-[12.5px] font-medium hover:opacity-90"
                >
                  Approve once & Remember
                </button>
                <button
                  onClick={() => setShowDeny(true)}
                  style={{
                    backgroundColor: 'var(--accent-rose-soft)',
                    color: 'var(--accent-rose)',
                  }}
                  className="px-3.5 py-2 rounded-lg text-[12.5px] font-medium hover:opacity-90"
                >
                  Deny with Feedback
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// --- Live Runs View ---
function LiveRunsView({ tasks, maxSlots, autoCompactWindow, autoRun, onPauseTask, onInspect, onDispatchNext }) {
  const active = tasks.filter((t) => t.status === 'running' || t.status === 'planning');
  const idleCount = Math.max(0, maxSlots - active.length);

  return (
    <div className="p-4 flex flex-col gap-4">
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        {active.map((task) => (
          <div
            key={task.id}
            style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
            className="rounded-xl border overflow-hidden flex flex-col shadow-sm"
          >
            {/* Card Header */}
            <div className="px-4 py-3 border-b flex items-center justify-between gap-2" style={{ borderColor: 'var(--border-hairline)', backgroundColor: 'var(--bg-surface)' }}>
              <div className="flex items-center gap-2.5 min-w-0">
                <span
                  className={`w-2 h-2 rounded-full shrink-0 ${autoRun ? 'animate-pulse' : ''}`}
                  style={{ backgroundColor: task.status === 'planning' ? 'var(--accent-indigo)' : 'var(--accent-brand)' }}
                />
                <span className="font-mono-code font-semibold text-[12px]">{task.id}</span>
                <span className="truncate text-[12.5px] font-medium">{task.title}</span>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  onClick={() => onPauseTask(task.id)}
                  className="p-1.5 rounded border hover:opacity-80"
                  title="Pause & return to Backlog"
                  style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
                >
                  <Square className="w-3.5 h-3.5" />
                </button>
                <button
                  onClick={() => onInspect(task.id)}
                  className="px-2 py-1 rounded border text-[11px] font-medium"
                  style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
                >
                  Open Inspector
                </button>
              </div>
            </div>

            {/* Telemetry Strip */}
            <div className="px-4 py-2 border-b flex items-center justify-between gap-3 text-[11px] font-mono-code flex-wrap" style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}>
              <span className="truncate">{task.worktree}</span>
              <div className="flex items-center gap-3">
                <span>{formatDuration(task.runtimeSec)}</span>
                <span>${task.cost.toFixed(2)}</span>
                <span>{task.contextPct}% ctx</span>
              </div>
            </div>

            {/* Context Bar w/ Auto-Compact Line */}
            <div className="px-4 pt-2.5 pb-1 relative">
              <div className="h-1.5 w-full rounded-full overflow-hidden relative" style={{ backgroundColor: 'var(--border-hairline)' }}>
                <div
                  className="h-full rounded-full transition-all"
                  style={{
                    width: `${task.contextPct}%`,
                    backgroundColor: task.contextPct >= autoCompactWindow ? 'var(--accent-amber)' : 'var(--accent-brand)',
                  }}
                />
                <div
                  className="absolute top-0 bottom-0 w-[2px]"
                  style={{ left: `${autoCompactWindow}%`, backgroundColor: 'var(--text-muted)' }}
                  title={`Auto-compact threshold (${autoCompactWindow}%)`}
                />
              </div>
            </div>

            {/* Scrolling Console Trace */}
            <div
              className="p-3.5 font-mono-code text-[11px] flex flex-col gap-1.5 h-44 overflow-y-auto"
              style={{ backgroundColor: 'var(--bg-canvas)' }}
            >
              {task.trace.slice(-6).map((tr) => (
                <div key={tr.id} className="flex items-start gap-2">
                  <span style={{ color: 'var(--text-muted)' }}>{tr.time}</span>
                  <span
                    className="shrink-0 font-semibold"
                    style={{
                      color:
                        tr.type === 'Edit' || tr.type === 'Write'
                          ? 'var(--accent-brand)'
                          : tr.type === 'Bash'
                          ? 'var(--accent-emerald)'
                          : tr.type === 'UserSteer'
                          ? 'var(--accent-indigo)'
                          : 'var(--text-secondary)',
                    }}
                  >
                    {tr.tool}
                  </span>
                  <span className="truncate" style={{ color: 'var(--text-primary)' }}>
                    {tr.args}
                  </span>
                </div>
              ))}
            </div>
          </div>
        ))}

        {/* Empty Worker Slots */}
        {Array.from({ length: idleCount }).map((_, idx) => (
          <button
            key={`idle-${idx}`}
            onClick={onDispatchNext}
            style={{ borderColor: 'var(--border-strong)', color: 'var(--text-muted)' }}
            className="min-h-[240px] rounded-xl border border-dashed flex flex-col items-center justify-center gap-2 hover:opacity-90 transition"
          >
            <TerminalSquare className="w-6 h-6 opacity-60" />
            <span className="text-[12.5px] font-medium">Idle Worktree Slot #{active.length + idx + 1}</span>
            <span className="text-[11px] font-mono-code">Click to dispatch next queued task from Backlog</span>
          </button>
        ))}
      </div>
    </div>
  );
}

// --- Guardrails & Settings View ---
function SettingsView({ settings, setSettings, newDenyRule, setNewDenyRule, copiedJson, onCopyJson }) {
  const jsonPreview = JSON.stringify(
    {
      concurrency: { maxWorktrees: settings.maxConcurrent },
      budget: { dailyLimitUsd: settings.dailyBudgetCap, perTaskDefaultUsd: settings.perTaskBudget },
      permissions: {
        defaultMode: settings.permissionMode,
        deny: settings.denyRules,
      },
      context: { autoCompactThresholdPct: settings.autoCompactWindow },
      hooks: {
        PreToolUse: settings.hooks.preToolSecretGuard ? [{ matcher: 'Edit|Write|Bash', command: './scripts/secret-guard.sh' }] : [],
        PostToolUse: settings.hooks.postToolAutoFormat ? [{ matcher: 'Edit(*.ts,*.tsx,*.go)', command: 'prettier --write' }] : [],
        Stop: settings.hooks.stopTestGate ? [{ command: 'pnpm test --run' }] : [],
      },
    },
    null,
    2
  );

  return (
    <div className="p-5 grid grid-cols-1 xl:grid-cols-12 gap-5 max-w-6xl">
      <div className="xl:col-span-7 flex flex-col gap-4">
        <div className="p-4 rounded-xl border flex flex-col gap-4" style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}>
          <h3 className="font-semibold text-[13.5px]">Execution & Budget Guardrails</h3>

          <div>
            <div className="flex justify-between text-[12px] mb-1.5">
              <span>Max concurrent worktrees</span>
              <span className="font-mono-code">{settings.maxConcurrent} slots</span>
            </div>
            <input
              type="range"
              min={1}
              max={8}
              value={settings.maxConcurrent}
              onChange={(e) => setSettings({ ...settings, maxConcurrent: Number(e.target.value) })}
              className="w-full accent-[#d97757]"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1 text-[12px]">
              <span style={{ color: 'var(--text-secondary)' }}>Daily spend cap (USD)</span>
              <input
                type="number"
                value={settings.dailyBudgetCap}
                onChange={(e) => setSettings({ ...settings, dailyBudgetCap: Number(e.target.value) })}
                className="px-3 py-1.5 rounded-lg border font-mono-code text-[12px]"
                style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
              />
            </label>
            <label className="flex flex-col gap-1 text-[12px]">
              <span style={{ color: 'var(--text-secondary)' }}>Per-task default cap (USD)</span>
              <input
                type="number"
                step="0.25"
                value={settings.perTaskBudget}
                onChange={(e) => setSettings({ ...settings, perTaskBudget: Number(e.target.value) })}
                className="px-3 py-1.5 rounded-lg border font-mono-code text-[12px]"
                style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
              />
            </label>
          </div>

          <div>
            <div className="flex justify-between text-[12px] mb-1.5">
              <span>Auto-compact context threshold</span>
              <span className="font-mono-code">{settings.autoCompactWindow}%</span>
            </div>
            <input
              type="range"
              min={50}
              max={95}
              value={settings.autoCompactWindow}
              onChange={(e) => setSettings({ ...settings, autoCompactWindow: Number(e.target.value) })}
              className="w-full accent-[#6366f1]"
            />
          </div>

          <div>
            <div className="text-[12px] mb-1.5" style={{ color: 'var(--text-secondary)' }}>Default permission mode</div>
            <div className="flex gap-2 flex-wrap">
              {[
                { id: 'auto', label: 'auto' },
                { id: 'manual', label: 'manual' },
                { id: 'bypassPermissions', label: 'bypassPermissions (caution)' },
              ].map((m) => (
                <button
                  key={m.id}
                  onClick={() => setSettings({ ...settings, permissionMode: m.id })}
                  className="px-3 py-1.5 rounded-lg border font-mono-code text-[11.5px]"
                  style={{
                    borderColor:
                      settings.permissionMode === m.id
                        ? m.id === 'bypassPermissions'
                          ? 'var(--accent-rose)'
                          : 'var(--accent-brand)'
                        : 'var(--border-hairline)',
                    backgroundColor:
                      settings.permissionMode === m.id
                        ? m.id === 'bypassPermissions'
                          ? 'var(--accent-rose-soft)'
                          : 'var(--accent-brand-soft)'
                        : 'var(--bg-canvas)',
                  }}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Deny Rules */}
        <div className="p-4 rounded-xl border flex flex-col gap-3" style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}>
          <h3 className="font-semibold text-[13.5px]">Protected Path Deny Rules</h3>
          <div className="flex flex-wrap gap-2">
            {settings.denyRules.map((rule) => (
              <span
                key={rule}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border font-mono-code text-[11px]"
                style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
              >
                {rule}
                <button
                  onClick={() => setSettings({ ...settings, denyRules: settings.denyRules.filter((r) => r !== rule) })}
                  style={{ color: 'var(--text-muted)' }}
                >
                  <X className="w-3 h-3" />
                </button>
              </span>
            ))}
          </div>
          <div className="flex gap-2">
            <input
              value={newDenyRule}
              onChange={(e) => setNewDenyRule(e.target.value)}
              placeholder="e.g. Edit(secrets/**)"
              className="flex-1 px-3 py-1.5 rounded-lg border font-mono-code text-[12px]"
              style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
            />
            <button
              onClick={() => {
                if (!newDenyRule.trim()) return;
                setSettings({ ...settings, denyRules: [...settings.denyRules, newDenyRule.trim()] });
                setNewDenyRule('');
              }}
              className="px-3 py-1.5 rounded-lg text-[12px] font-medium"
              style={{ backgroundColor: 'var(--accent-brand)', color: '#fff' }}
            >
              Add Rule
            </button>
          </div>
        </div>

        {/* Lifecycle Hooks */}
        <div className="p-4 rounded-xl border flex flex-col gap-2.5" style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}>
          <h3 className="font-semibold text-[13.5px]">Lifecycle Hooks</h3>
          {[
            { key: 'preToolSecretGuard', label: 'PreToolUse · Secret guard scanner' },
            { key: 'postToolAutoFormat', label: 'PostToolUse · Auto-format modified files' },
            { key: 'stopTestGate', label: 'Stop · Run test suite quality gate' },
            { key: 'desktopNotifications', label: 'Notification · Alert on Needs You gates' },
          ].map((h) => (
            <label key={h.key} className="flex items-center justify-between py-1 cursor-pointer">
              <span className="text-[12.5px]">{h.label}</span>
              <input
                type="checkbox"
                checked={settings.hooks[h.key]}
                onChange={() =>
                  setSettings({
                    ...settings,
                    hooks: { ...settings.hooks, [h.key]: !settings.hooks[h.key] },
                  })
                }
                className="accent-[#10b981] w-4 h-4"
              />
            </label>
          ))}
        </div>
      </div>

      {/* Live .claude/settings.json Preview */}
      <div className="xl:col-span-5">
        <div
          className="rounded-xl border overflow-hidden sticky top-4"
          style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
        >
          <div className="px-4 py-2.5 border-b flex items-center justify-between" style={{ borderColor: 'var(--border-hairline)', backgroundColor: 'var(--bg-surface)' }}>
            <span className="font-mono-code text-[11.5px] font-medium">.claude/settings.json</span>
            <button
              onClick={onCopyJson}
              className="flex items-center gap-1 text-[11px] px-2 py-1 rounded border"
              style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
            >
              {copiedJson ? <Check className="w-3 h-3" style={{ color: 'var(--accent-emerald)' }} /> : <Copy className="w-3 h-3" />}
              {copiedJson ? 'Copied' : 'Copy'}
            </button>
          </div>
          <pre
            className="p-4 text-[11.5px] font-mono-code overflow-x-auto leading-relaxed"
            style={{ backgroundColor: 'var(--bg-canvas)', color: 'var(--text-primary)' }}
          >
            {jsonPreview}
          </pre>
        </div>
      </div>
    </div>
  );
}

// --- Task Inspector Drawer ---
function TaskInspectorDrawer({ task, onClose, onMoveTask, onResolveGate, onSteer, onToggleAcc, onAddAcc, pushToast }) {
  const [tab, setTab] = useState('overview'); // overview | trace | diff | hooks
  const [steerText, setSteerText] = useState('');
  const [newAcc, setNewAcc] = useState('');
  const [activeDiffIdx, setActiveDiffIdx] = useState(0);

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="flex-1 bg-black/50 backdrop-blur-[1px]" onClick={onClose} />
      <aside
        style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-hairline)' }}
        className="w-full max-w-2xl border-l h-full flex flex-col shadow-2xl"
      >
        {/* Drawer Header */}
        <div className="p-4 border-b flex flex-col gap-3" style={{ borderColor: 'var(--border-hairline)' }}>
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="font-mono-code text-[12px] font-semibold" style={{ color: 'var(--accent-brand)' }}>
                {task.id}
              </span>
              <select
                value={task.status}
                onChange={(e) => onMoveTask(task.id, e.target.value)}
                className="px-2 py-0.5 rounded border text-[11.5px] font-medium"
                style={{ backgroundColor: 'var(--bg-elevated)', borderColor: 'var(--border-hairline)' }}
              >
                {COLUMNS.map((c) => (
                  <option key={c.id} value={c.id}>{c.label}</option>
                ))}
              </select>
            </div>
            <button onClick={onClose} className="p-1 rounded hover:opacity-75" style={{ color: 'var(--text-secondary)' }}>
              <X className="w-4 h-4" />
            </button>
          </div>
          <h2 className="text-[16px] font-semibold leading-snug">{task.title}</h2>
          <div className="flex items-center gap-3 flex-wrap text-[11px] font-mono-code" style={{ color: 'var(--text-secondary)' }}>
            <span className="flex items-center gap-1"><GitBranch className="w-3 h-3" />{task.branch}</span>
            <button
              onClick={() => pushToast(`Copied ${task.worktree}`, 'info')}
              className="flex items-center gap-1 hover:underline"
            >
              <FolderGit2 className="w-3 h-3" />{task.worktree}
            </button>
            <span>{task.agent}</span>
            <span>{formatDuration(task.runtimeSec)} · ${task.cost.toFixed(2)}</span>
          </div>
        </div>

        {/* Inline Action Banner for Needs You */}
        {task.status === 'needs_you' && (
          <div
            className="px-4 py-3 border-b flex items-center justify-between gap-3 flex-wrap"
            style={{ backgroundColor: 'var(--accent-amber-soft)', borderColor: 'var(--border-hairline)' }}
          >
            <div className="text-[12px] flex items-center gap-2" style={{ color: 'var(--accent-amber)' }}>
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span className="font-medium">{task.gateReason}:</span>
              <span className="font-mono-code truncate max-w-[260px]">{task.gateSummary}</span>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={() => onResolveGate(task.id, 'approve')}
                className="px-2.5 py-1 rounded text-[11.5px] font-medium text-white"
                style={{ backgroundColor: 'var(--accent-emerald)' }}
              >
                Approve
              </button>
              <button
                onClick={() => onResolveGate(task.id, 'deny', 'Revise approach')}
                className="px-2.5 py-1 rounded text-[11.5px] font-medium"
                style={{ backgroundColor: 'var(--accent-rose-soft)', color: 'var(--accent-rose)' }}
              >
                Deny
              </button>
            </div>
          </div>
        )}

        {/* Tabs */}
        <div className="px-4 flex gap-4 border-b text-[12.5px] font-medium" style={{ borderColor: 'var(--border-hairline)' }}>
          {[
            { id: 'overview', label: 'Overview' },
            { id: 'trace', label: `Live Trace (${task.trace.length})` },
            { id: 'diff', label: task.prNumber ? `Diff & PR #${task.prNumber}` : 'Diff & PR' },
            { id: 'hooks', label: 'Hooks & Config' },
          ].map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className="py-2.5 border-b-2 transition"
              style={{
                borderColor: tab === t.id ? 'var(--accent-brand)' : 'transparent',
                color: tab === t.id ? 'var(--text-primary)' : 'var(--text-secondary)',
              }}
            >
              {t.label}
            </button>
          ))}
        </div>

        {/* Tab Body */}
        <div className="flex-1 overflow-y-auto p-4">
          {tab === 'overview' && (
            <div className="flex flex-col gap-5">
              <div>
                <div className="text-[11px] uppercase tracking-wider font-semibold mb-1.5" style={{ color: 'var(--text-muted)' }}>
                  Specification Prompt
                </div>
                <p
                  className="p-3 rounded-lg border text-[12.5px] leading-relaxed"
                  style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
                >
                  {task.prompt}
                </p>
              </div>

              <div>
                <div className="text-[11px] uppercase tracking-wider font-semibold mb-1.5" style={{ color: 'var(--text-muted)' }}>
                  Acceptance Criteria
                </div>
                <div className="flex flex-col gap-1.5">
                  {task.acceptance.map((a) => (
                    <label
                      key={a.id}
                      className="flex items-center gap-2.5 p-2 rounded-lg border cursor-pointer text-[12.5px]"
                      style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
                    >
                      <input
                        type="checkbox"
                        checked={a.done}
                        onChange={() => onToggleAcc(task.id, a.id)}
                        className="accent-[#10b981]"
                      />
                      <span className={a.done ? 'line-through opacity-60' : ''}>{a.text}</span>
                    </label>
                  ))}
                  <div className="flex gap-2 mt-1">
                    <input
                      value={newAcc}
                      onChange={(e) => setNewAcc(e.target.value)}
                      placeholder="Add acceptance criterion..."
                      className="flex-1 px-2.5 py-1.5 rounded-lg border text-[12px]"
                      style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
                    />
                    <button
                      onClick={() => { onAddAcc(task.id, newAcc); setNewAcc(''); }}
                      className="px-3 py-1.5 rounded-lg text-[12px] font-medium border"
                      style={{ borderColor: 'var(--border-hairline)' }}
                    >
                      Add
                    </button>
                  </div>
                </div>
              </div>

              <div>
                <div className="text-[11px] uppercase tracking-wider font-semibold mb-1.5" style={{ color: 'var(--text-muted)' }}>
                  Context Files Loaded
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {task.contextFiles.map((f) => (
                    <span
                      key={f}
                      className="px-2 py-1 rounded border font-mono-code text-[11px]"
                      style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
                    >
                      {f}
                    </span>
                  ))}
                </div>
              </div>

              <div>
                <div className="flex justify-between text-[11.5px] mb-1">
                  <span style={{ color: 'var(--text-secondary)' }}>Per-task budget</span>
                  <span className="font-mono-code">${task.cost.toFixed(2)} / ${task.budget.toFixed(2)}</span>
                </div>
                <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--border-hairline)' }}>
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.min(100, (task.cost / task.budget) * 100)}%`,
                      backgroundColor: 'var(--accent-emerald)',
                    }}
                  />
                </div>
              </div>
            </div>
          )}

          {tab === 'trace' && (
            <div className="flex flex-col gap-3 h-full">
              <div className="flex-1 flex flex-col gap-2">
                {task.trace.map((tr) => (
                  <div
                    key={tr.id}
                    className="p-3 rounded-lg border font-mono-code text-[11.5px] flex flex-col gap-1"
                    style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
                  >
                    <div className="flex items-center justify-between">
                      <span
                        className="font-semibold"
                        style={{
                          color:
                            tr.status === 'amber'
                              ? 'var(--accent-amber)'
                              : tr.status === 'indigo'
                              ? 'var(--accent-indigo)'
                              : tr.type === 'Edit' || tr.type === 'Write'
                              ? 'var(--accent-brand)'
                              : 'var(--accent-emerald)',
                        }}
                      >
                        {tr.type} · {tr.tool}
                      </span>
                      <span style={{ color: 'var(--text-muted)' }}>{tr.time} · {tr.duration}</span>
                    </div>
                    <div>{tr.args}</div>
                    <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>→ {tr.output}</div>
                  </div>
                ))}
                {task.trace.length === 0 && (
                  <div className="py-10 text-center text-[12px]" style={{ color: 'var(--text-muted)' }}>
                    No trace entries yet. Dispatch this task to start streaming tool calls.
                  </div>
                )}
              </div>

              <div className="flex gap-2 pt-2 border-t" style={{ borderColor: 'var(--border-hairline)' }}>
                <input
                  value={steerText}
                  onChange={(e) => setSteerText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && steerText.trim()) {
                      onSteer(task.id, steerText);
                      setSteerText('');
                    }
                  }}
                  placeholder="Steer agent mid-session..."
                  className="flex-1 px-3 py-2 rounded-lg border text-[12px]"
                  style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
                />
                <button
                  onClick={() => {
                    onSteer(task.id, steerText);
                    setSteerText('');
                  }}
                  className="px-3.5 py-2 rounded-lg text-[12px] font-medium flex items-center gap-1.5"
                  style={{ backgroundColor: 'var(--accent-brand)', color: '#fff' }}
                >
                  <Send className="w-3.5 h-3.5" /> Send
                </button>
              </div>
            </div>
          )}

          {tab === 'diff' && (
            <div className="flex flex-col gap-3">
              {task.diffFiles && task.diffFiles.length > 0 ? (
                <>
                  <div className="flex items-center justify-between flex-wrap gap-2">
                    <div className="font-mono-code text-[11.5px] flex items-center gap-2">
                      <span style={{ color: 'var(--accent-emerald)' }}>+{task.diffStats.add}</span>
                      <span style={{ color: 'var(--accent-rose)' }}>−{task.diffStats.del}</span>
                      <span style={{ color: 'var(--text-muted)' }}>· {task.diffStats.files} files</span>
                    </div>
                    <div className="flex gap-2">
                      <button
                        onClick={() => onMoveTask(task.id, 'running')}
                        className="px-3 py-1.5 rounded-lg border text-[11.5px] font-medium"
                        style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-secondary)' }}
                      >
                        Request Changes
                      </button>
                      <button
                        onClick={() => onMoveTask(task.id, 'done')}
                        className="px-3 py-1.5 rounded-lg text-[11.5px] font-medium text-white flex items-center gap-1.5"
                        style={{ backgroundColor: 'var(--accent-emerald)' }}
                      >
                        <GitMerge className="w-3.5 h-3.5" /> Merge PR & Remove Worktree
                      </button>
                    </div>
                  </div>
                  <div className="flex gap-1.5 overflow-x-auto pb-1">
                    {task.diffFiles.map((df, i) => (
                      <button
                        key={df.path}
                        onClick={() => setActiveDiffIdx(i)}
                        className="px-2.5 py-1 rounded border font-mono-code text-[11px] whitespace-nowrap"
                        style={{
                          backgroundColor: activeDiffIdx === i ? 'var(--bg-elevated)' : 'var(--bg-card)',
                          borderColor: activeDiffIdx === i ? 'var(--accent-brand)' : 'var(--border-hairline)',
                        }}
                      >
                        {df.path}
                      </button>
                    ))}
                  </div>
                  <div
                    className="rounded-xl border overflow-hidden font-mono-code text-[11.5px]"
                    style={{ backgroundColor: 'var(--bg-canvas)', borderColor: 'var(--border-hairline)' }}
                  >
                    {task.diffFiles[activeDiffIdx]?.lines.map((line, i) => (
                      <div
                        key={i}
                        className="px-3 py-0.5 flex gap-3 whitespace-pre overflow-x-auto"
                        style={{
                          backgroundColor:
                            line.type === 'add'
                              ? 'var(--diff-add-bg)'
                              : line.type === 'del'
                              ? 'var(--diff-del-bg)'
                              : 'transparent',
                          color:
                            line.type === 'add'
                              ? 'var(--diff-add-text)'
                              : line.type === 'del'
                              ? 'var(--diff-del-text)'
                              : 'var(--text-primary)',
                        }}
                      >
                        <span className="w-6 shrink-0 text-right opacity-50">{line.ln}</span>
                        <span>{line.type === 'add' ? '+' : line.type === 'del' ? '-' : ' '} {line.text}</span>
                      </div>
                    ))}
                  </div>
                </>
              ) : (
                <div className="py-12 text-center text-[12.5px]" style={{ color: 'var(--text-muted)' }}>
                  No git diff ready yet. Once this task completes checks, the unified diff and PR actions will appear here.
                </div>
              )}
            </div>
          )}

          {tab === 'hooks' && (
            <div className="flex flex-col gap-3">
              {task.hooks.map((h) => (
                <div
                  key={`${h.phase}-${h.name}`}
                  className="p-3 rounded-lg border flex items-center justify-between"
                  style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
                >
                  <div>
                    <div className="font-mono-code text-[12px] font-semibold">{h.phase} → {h.name}</div>
                    <div className="font-mono-code text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      matcher: {h.matcher}
                    </div>
                  </div>
                  <div className="flex items-center gap-2 font-mono-code text-[11px]">
                    <span style={{ color: 'var(--text-muted)' }}>{h.ms}ms</span>
                    <span
                      className="px-2 py-0.5 rounded-full uppercase"
                      style={{
                        backgroundColor:
                          h.status === 'pass'
                            ? 'var(--accent-emerald-soft)'
                            : h.status === 'fail'
                            ? 'var(--accent-rose-soft)'
                            : 'var(--bg-elevated)',
                        color:
                          h.status === 'pass'
                            ? 'var(--accent-emerald)'
                            : h.status === 'fail'
                            ? 'var(--accent-rose)'
                            : 'var(--text-muted)',
                      }}
                    >
                      {h.status}
                    </span>
                  </div>
                </div>
              ))}
              {task.mcpCalls.length > 0 && (
                <div className="mt-2">
                  <div className="text-[11px] uppercase tracking-wider font-semibold mb-1.5" style={{ color: 'var(--text-muted)' }}>
                    MCP Server Calls
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {task.mcpCalls.map((m) => (
                      <span
                        key={m}
                        className="px-2 py-1 rounded border font-mono-code text-[11px]"
                        style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
                      >
                        {m}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}

// --- New Task Modal ---
function NewTaskModal({ tasks, activeRepo, defaultBudget, onClose, onCreate }) {
  const [title, setTitle] = useState('');
  const [prompt, setPrompt] = useState('');
  const [repo, setRepo] = useState(activeRepo);
  const [priority, setPriority] = useState('high');
  const [agent, setAgent] = useState(AGENT_PRESETS[0].label);
  const [permissionMode, setPermissionMode] = useState('auto');
  const [budget, setBudget] = useState(defaultBudget);
  const [blockedBy, setBlockedBy] = useState('');
  const [isolated, setIsolated] = useState(true);
  const [autoStart, setAutoStart] = useState(true);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-[1px]">
      <div
        style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-strong)' }}
        className="w-full max-w-lg rounded-2xl border shadow-2xl overflow-hidden flex flex-col"
      >
        <div className="px-5 py-3.5 border-b flex items-center justify-between" style={{ borderColor: 'var(--border-hairline)' }}>
          <h3 className="font-semibold text-[14px]">Create Autonomous Task</h3>
          <button onClick={onClose} style={{ color: 'var(--text-secondary)' }}><X className="w-4 h-4" /></button>
        </div>

        <div className="p-5 flex flex-col gap-3.5">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Task title (e.g. Add rate limit header to GraphQL endpoint)"
            className="w-full px-3 py-2 rounded-lg border text-[13px] font-medium"
            style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
          />
          <textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="Specification prompt for Claude Code..."
            rows={3}
            className="w-full px-3 py-2 rounded-lg border text-[12.5px]"
            style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
          />
          <div className="grid grid-cols-2 gap-3 text-[12px]">
            <label className="flex flex-col gap-1">
              <span style={{ color: 'var(--text-secondary)' }}>Repository</span>
              <select
                value={repo}
                onChange={(e) => setRepo(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border font-mono-code"
                style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
              >
                {REPOS.filter((r) => r.id !== 'all').map((r) => (
                  <option key={r.id} value={r.id}>{r.name}</option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1">
              <span style={{ color: 'var(--text-secondary)' }}>Agent Preset</span>
              <select
                value={agent}
                onChange={(e) => setAgent(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border font-mono-code"
                style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
              >
                {AGENT_PRESETS.map((a) => (
                  <option key={a.id} value={a.label}>{a.label}</option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1">
              <span style={{ color: 'var(--text-secondary)' }}>Priority</span>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border"
                style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
              >
                <option value="urgent">Urgent</option>
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
            </label>
            <label className="flex flex-col gap-1">
              <span style={{ color: 'var(--text-secondary)' }}>Permission Mode</span>
              <select
                value={permissionMode}
                onChange={(e) => setPermissionMode(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border font-mono-code"
                style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
              >
                <option value="auto">auto</option>
                <option value="manual">manual</option>
                <option value="plan">plan-only</option>
              </select>
            </label>
            <label className="flex flex-col gap-1">
              <span style={{ color: 'var(--text-secondary)' }}>Budget Cap (USD)</span>
              <input
                type="number"
                step="0.25"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border font-mono-code"
                style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span style={{ color: 'var(--text-secondary)' }}>Blocked By</span>
              <select
                value={blockedBy}
                onChange={(e) => setBlockedBy(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border font-mono-code"
                style={{ backgroundColor: 'var(--bg-card)', borderColor: 'var(--border-hairline)' }}
              >
                <option value="">None</option>
                {tasks.filter((t) => t.status !== 'done').map((t) => (
                  <option key={t.id} value={t.id}>{t.id}</option>
                ))}
              </select>
            </label>
          </div>

          <div className="flex items-center gap-5 pt-1 text-[12px]">
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={isolated} onChange={(e) => setIsolated(e.target.checked)} className="accent-[#d97757]" />
              Isolate in git worktree
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={autoStart} onChange={(e) => setAutoStart(e.target.checked)} className="accent-[#10b981]" />
              Auto-start immediately
            </label>
          </div>
        </div>

        <div className="px-5 py-3.5 border-t flex justify-end gap-2" style={{ borderColor: 'var(--border-hairline)' }}>
          <button onClick={onClose} className="px-3.5 py-1.5 rounded-lg text-[12px]" style={{ color: 'var(--text-secondary)' }}>
            Cancel
          </button>
          <button
            disabled={!title.trim()}
            onClick={() => onCreate({ title, prompt, repo, priority, agent, permissionMode, budget, blockedBy, isolated, autoStart })}
            className="px-4 py-1.5 rounded-lg text-[12px] font-medium text-white disabled:opacity-40"
            style={{ backgroundColor: 'var(--accent-brand)' }}
          >
            Create Task
          </button>
        </div>
      </div>
    </div>
  );
}

// --- Command Palette ---
function CommandPaletteModal({ query, setQuery, tasks, autoRun, pendingTop, onClose, onJumpView, onToggleAuto, onNewTask, onSelectTask, onApproveTop }) {
  const actions = [
    { label: 'Create New Task', k: 'N', run: onNewTask },
    { label: autoRun ? 'Pause Auto-Run' : 'Resume Auto-Run', k: 'A', run: onToggleAuto },
    ...(pendingTop ? [{ label: `Approve top gate: ${pendingTop.id}`, k: '↵', run: onApproveTop }] : []),
    { label: 'Jump to Board', k: '1', run: () => onJumpView('board') },
    { label: 'Jump to Task List', k: '2', run: () => onJumpView('list') },
    { label: 'Jump to Approvals Inbox', k: '3', run: () => onJumpView('approvals') },
    { label: 'Jump to Live Runs', k: '4', run: () => onJumpView('live') },
    { label: 'Jump to Guardrails & Settings', k: '5', run: () => onJumpView('settings') },
  ];

  const q = query.trim().toLowerCase();
  const filteredActions = actions.filter((a) => a.label.toLowerCase().includes(q));
  const filteredTasks = tasks.filter(
    (t) => t.id.toLowerCase().includes(q) || t.title.toLowerCase().includes(q)
  ).slice(0, 5);

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center pt-24 p-4 bg-black/60 backdrop-blur-[1px]" onClick={onClose}>
      <div
        onClick={(e) => e.stopPropagation()}
        style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-strong)' }}
        className="w-full max-w-lg rounded-2xl border shadow-2xl overflow-hidden"
      >
        <div className="flex items-center px-4 border-b" style={{ borderColor: 'var(--border-hairline)' }}>
          <Search className="w-4 h-4 mr-2.5" style={{ color: 'var(--text-muted)' }} />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search tasks, jump to view, or run command..."
            className="w-full py-3 bg-transparent text-[13px] focus:outline-none"
          />
          <span className="font-mono-code text-[10px] px-1.5 py-0.5 rounded border" style={{ borderColor: 'var(--border-hairline)', color: 'var(--text-muted)' }}>
            ESC
          </span>
        </div>
        <div className="max-h-80 overflow-y-auto p-2 flex flex-col gap-1">
          {filteredActions.map((a) => (
            <button
              key={a.label}
              onClick={a.run}
              className="w-full flex items-center justify-between px-3 py-2 rounded-lg text-[12.5px] hover:opacity-90 text-left"
              style={{ backgroundColor: 'var(--bg-card)' }}
            >
              <span>{a.label}</span>
              <span className="font-mono-code text-[10.5px]" style={{ color: 'var(--text-muted)' }}>{a.k}</span>
            </button>
          ))}
          {filteredTasks.length > 0 && (
            <div className="text-[10.5px] uppercase tracking-wider font-semibold px-3 pt-2 pb-1" style={{ color: 'var(--text-muted)' }}>
              Tasks
            </div>
          )}
          {filteredTasks.map((t) => (
            <button
              key={t.id}
              onClick={() => onSelectTask(t.id)}
              className="w-full flex items-center justify-between px-3 py-2 rounded-lg text-[12px] hover:opacity-90 text-left"
              style={{ backgroundColor: 'var(--bg-card)' }}
            >
              <span className="truncate">
                <span className="font-mono-code mr-2" style={{ color: 'var(--accent-brand)' }}>{t.id}</span>
                {t.title}
              </span>
              <StatusBadge status={t.status} />
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}