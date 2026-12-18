import React, { memo, useState, useCallback, useRef, useEffect, useMemo, Fragment } from 'react'
import { Handle, Position } from '@xyflow/react'
import { useWorkflowStore } from '../stores/workflowStore'
import { useExecutionStore } from '../stores/executionStore'
import { useUiStore } from '../stores/uiStore'
import { useStepDataStore } from '../stores/stepDataStore'
import { NodeIcon } from './NodeIcons'
import { getNodeInputHandles, getNodeOutputHandles } from '../utils/nodeHandles'

const CATEGORY_COLORS = {
  Trigger: '#10b981',
  trigger: '#10b981',
  Triggers: '#10b981',
  triggers: '#10b981',
  Flow: '#38bdf8',
  flow: '#38bdf8',
  Actions: '#a855f7',
  actions: '#a855f7',
  Action: '#a855f7',
  action: '#a855f7',
  Communication: '#10b981',
  communication: '#10b981',
  Database: '#8b5cf6',
  database: '#8b5cf6',
  Transform: '#f59e0b',
  transform: '#f59e0b',
  'Data Transformation': '#f59e0b',
  'data transformation': '#f59e0b',
  Logic: '#06b6d4',
  logic: '#06b6d4',
  AI: '#ec4899',
  ai: '#ec4899',
  'AI & Agents': '#ec4899',
  api: '#3b82f6',
  API: '#3b82f6',
  CRM: '#0284c7',
  crm: '#0284c7',
  'CRM & Sales': '#0284c7',
  Analytics: '#14b8a6',
  analytics: '#14b8a6',
  Productivity: '#84cc16',
  productivity: '#84cc16',
  DevOps: '#f97316',
  devops: '#f97316',
  Developer: '#f97316',
  developer: '#f97316',
  Marketing: '#f43f5e',
  marketing: '#f43f5e',
  Finance: '#10b981',
  finance: '#10b981',
  Connectors: '#10b981',
  connectors: '#10b981',
}

function ContextMenu({ x, y, nodeId, isPinned, onPin, onUnpin, onClose }) {
  const menuRef = useRef(null)
  const deleteNodes = useWorkflowStore((s) => s.deleteNodes)
  const duplicateNodes = useWorkflowStore((s) => s.duplicateNodes)
  const openNodeEditor = useUiStore((s) => s.openNodeEditor)
  const workflowId = useWorkflowStore((s) => s.workflow?.id)
  const workflowActive = useWorkflowStore((s) => Boolean(s.workflow?.active))
  const loadExecution = useExecutionStore((s) => s.load)
  const [runningStep, setRunningStep] = useState(false)

  useEffect(() => {
    let active = true
    function handlePointer(e) {
      if (!active) return
      if (menuRef.current && !menuRef.current.contains(e.target)) {
        onClose()
      }
    }
    function handleKey(e) {
      if (e.key === 'Escape') onClose()
    }

    // Delay listener registration by one animation frame so the contextmenu event itself doesn't close it
    const frame = requestAnimationFrame(() => {
      window.addEventListener('pointerdown', handlePointer, true)
      window.addEventListener('mousedown', handlePointer, true)
      window.addEventListener('touchstart', handlePointer, true)
      window.addEventListener('contextmenu', handlePointer, true)
      window.addEventListener('keydown', handleKey, true)
      window.addEventListener('wheel', onClose, { passive: true, capture: true })
    })

    return () => {
      active = false
      cancelAnimationFrame(frame)
      window.removeEventListener('pointerdown', handlePointer, true)
      window.removeEventListener('mousedown', handlePointer, true)
      window.removeEventListener('touchstart', handlePointer, true)
      window.removeEventListener('contextmenu', handlePointer, true)
      window.removeEventListener('keydown', handleKey, true)
      window.removeEventListener('wheel', onClose, { capture: true })
    }
  }, [onClose])

  const handleTestStep = async () => {
    if (!workflowId || runningStep || workflowActive) return
    setRunningStep(true)
    try {
      try { await useWorkflowStore.getState().save() } catch {}
      const { api } = await import('../api')
      const currentExecId = useExecutionStore.getState().executionId
      const res = await api.runNode(workflowId, nodeId, currentExecId)
      if (res?.execution_id) {
        await loadExecution(res.execution_id)
      }
      onClose()
    } catch (err) {
      alert('Test step failed: ' + err.message)
    } finally {
      setRunningStep(false)
    }
  }

  const handleRunToHere = async () => {
    if (!workflowId || runningStep || workflowActive) return
    setRunningStep(true)
    try {
      try { await useWorkflowStore.getState().save() } catch {}
      const { api } = await import('../api')
      const res = await api.runToNode(workflowId, nodeId)
      if (res?.execution_id) {
        await loadExecution(res.execution_id)
      }
      onClose()
    } catch (err) {
      alert('Run to here failed: ' + err.message)
    } finally {
      setRunningStep(false)
    }
  }

  return (
    <div
      ref={menuRef}
      className="node-context-menu"
      style={{ left: x, top: y }}
      role="menu"
      aria-label="Node actions"
      onClick={(e) => e.stopPropagation()}
    >
      <button type="button" role="menuitem" onClick={() => { openNodeEditor(nodeId); onClose() }}>
        <span className="ctx-icon">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
            <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z" />
          </svg>
        </span>
        <span className="ctx-label">Open</span>
        <span className="ctx-shortcut">Enter</span>
      </button>

      <div className="ctx-sep" role="separator" />

      <button
        type="button"
        role="menuitem"
        onClick={handleTestStep}
        disabled={runningStep || workflowActive}
        title={workflowActive ? 'Workflow is active — deactivate it to run steps manually' : undefined}
      >
        <span className="ctx-icon" style={{ color: 'var(--primary, #10b981)' }}>
          ▶
        </span>
        <span className="ctx-label">{runningStep ? 'Testing…' : 'Test Step (Run Node)'}</span>
      </button>

      <button
        type="button"
        role="menuitem"
        onClick={handleRunToHere}
        disabled={runningStep || workflowActive}
        title={workflowActive ? 'Workflow is active — deactivate it to run steps manually' : undefined}
      >
        <span className="ctx-icon" style={{ color: '#10b981', display: 'flex', alignItems: 'center' }}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
            <polygon points="13 19 22 12 13 5 13 19" />
            <polygon points="2 19 11 12 2 5 2 19" />
          </svg>
        </span>
        <span className="ctx-label">Run to Here</span>
      </button>

      {isPinned ? (
        <button type="button" role="menuitem" onClick={() => { onUnpin(); onClose() }}>
          <span className="ctx-icon" style={{ display: 'flex', alignItems: 'center' }}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <line x1="12" y1="17" x2="12" y2="22" />
              <path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V17z" />
            </svg>
          </span>
          <span className="ctx-label">Unpin Mock Data</span>
        </button>
      ) : (
        <button type="button" role="menuitem" onClick={() => { onPin(); onClose() }}>
          <span className="ctx-icon" style={{ display: 'flex', alignItems: 'center' }}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <line x1="12" y1="17" x2="12" y2="22" />
              <path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V17z" />
            </svg>
          </span>
          <span className="ctx-label">Pin Output Data</span>
        </button>
      )}

      <div className="ctx-sep" role="separator" />

      <button type="button" role="menuitem" onClick={() => { duplicateNodes([nodeId]); onClose() }}>
        <span className="ctx-icon">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
          </svg>
        </span>
        <span className="ctx-label">Duplicate</span>
        <span className="ctx-shortcut">Ctrl+D</span>
      </button>
      <div className="ctx-sep" role="separator" />
      <button type="button" role="menuitem" className="ctx-danger" onClick={() => { deleteNodes([nodeId]); onClose() }}>
        <span className="ctx-icon">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="3 6 5 6 21 6" />
            <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
            <line x1="10" y1="11" x2="10" y2="17" />
            <line x1="14" y1="11" x2="14" y2="17" />
          </svg>
        </span>
        <span className="ctx-label">Delete</span>
        <span className="ctx-shortcut">Del</span>
      </button>
    </div>
  )
}

const FRIENDLY_NODE_LABELS = {
  // Triggers
  'manual_trigger': 'Manual Trigger',
  'schedule': 'Schedule Trigger',
  'webhook': 'Webhook Trigger',
  'chat_trigger': 'Chat Trigger',
  'form_trigger': 'Form Trigger',
  'salesforce_trigger': 'Salesforce Trigger',
  'salesforce_poll_trigger': 'Salesforce Record Trigger',
  'google_sheets_trigger': 'Google Sheets Trigger',
  'hubspot_trigger': 'HubSpot Trigger',
  'sftp_trigger': 'SFTP Trigger',
  'error_trigger': 'Error Trigger',
  'execute_workflow_trigger': 'Workflow Trigger',
  'sub_workflow_trigger': 'Workflow Trigger',
  'when_executed_by_another_workflow': 'Workflow Trigger',
  'rss_feed': 'RSS Feed Trigger',

  // Core Data & API Nodes
  'flowsmith.data_load': 'CSV Parser',
  'data_load': 'CSV Parser',
  'csv': 'CSV Parser',
  'csv_parser': 'CSV Parser',
  'dataload': 'CSV Parser',
  'http_request': 'HTTP Request',
  'graphql': 'GraphQL Query',
  'soap_request': 'SOAP Request',
  'websocket': 'WebSocket',
  'code': 'Code (Python / JS)',
  'database_query': 'Database Query',
  'data_table': 'Data Table',
  'send_email': 'Send Email',
  'email_read': 'Read Email',
  'file_io': 'File I/O',
  'ftp': 'FTP Client',
  'ssh': 'SSH Command',
  'git': 'Git Ops',

  // Flow & Logic
  'if_condition': 'If / Else',
  'if': 'If / Else',
  'filter': 'Filter',
  'switch': 'Switch',
  'loop': 'Loop',
  'loop_over_items': 'Loop Items',
  'loop_while': 'Loop While',
  'split': 'Split Items',
  'split_out': 'Split Out',
  'merge': 'Merge Streams',
  'aggregate': 'Aggregate',
  'item_lists': 'Item Lists',
  'router': 'Smart Router',
  'wait': 'Wait / Delay',
  'stop_and_error': 'Stop & Error',
  'human_approval': 'Human Approval',
  'sub_workflow': 'Sub-Workflow',
  'execute_sub_workflow': 'Sub-Workflow',
  'compare_datasets': 'Compare Datasets',
  'noop': 'No-Op (Pass)',

  // Transform & Utilities
  'set_variable': 'Set Variable',
  'set_data': 'Set Values',
  'rename_keys': 'Rename Keys',
  'csv_json_transform': 'CSV / JSON Convert',
  'crypto_tools': 'Crypto Tools',
  'date_time': 'Date & Time',
  'markdown_text': 'Markdown Text',
  'string_tools': 'String Tools',
  'xml_ops': 'XML Ops',
  'compression': 'Zip / Unzip',
  'html_extract': 'HTML Extract',
  'pagination': 'Pagination',
  'respond_to_webhook': 'Respond to Webhook',

  // Token & Auth Nodes
  'token_fetch': 'Token Fetch',
  'token_manager': 'Token Manager',
  'token_store': 'Token Store',
  'auth_fetch': 'Fetch Auth Token',
  'auth_store': 'Store Auth Token',

  // AI & RAG
  'ai': 'AI / LLM',
  'ai_agent': 'AI Agent',
  'embeddings': 'Embeddings',
  'reranker': 'Reranker',
  'text_splitter': 'Text Splitter',
  'rag_pipeline': 'RAG Pipeline',
  'memory': 'Agent Memory',
  'output_parser': 'Output Parser',
  'openai': 'OpenAI',
  'anthropic': 'Anthropic',
  'gemini': 'Google Gemini',
  'pinecone': 'Pinecone',

  // CRM & Sales Connectors
  'salesforce': 'Salesforce',
  'dynamics_crm': 'Dynamics 365',
  'hubspot': 'HubSpot',
  'pipedrive': 'Pipedrive',
  'zoho_crm': 'Zoho CRM',
  'freshsales': 'Freshsales',
  'netsuite': 'NetSuite',

  // Communication Connectors
  'slack': 'Slack',
  'telegram': 'Telegram',
  'discord': 'Discord',
  'msteams': 'MS Teams',
  'twilio': 'Twilio',
  'whatsapp': 'WhatsApp',
  'gmail': 'Gmail',
  'outlook': 'Outlook',
  'resend': 'Resend',
  'emmas_diary': "Emma's Diary",
  'sendgrid': 'SendGrid',
  'mailchimp': 'Mailchimp',
  'brevo': 'Brevo',
  'activecampaign': 'ActiveCampaign',

  // Productivity & Project Management
  'google_sheets': 'Google Sheets',
  'google_calendar': 'Google Calendar',
  'google_docs': 'Google Docs',
  'google_drive': 'Google Drive',
  'notion': 'Notion',
  'airtable': 'Airtable',
  'asana': 'Asana',
  'clickup': 'ClickUp',
  'coda': 'Coda',
  'linear': 'Linear',
  'monday': 'Monday.com',
  'todoist': 'Todoist',
  'trello': 'Trello',
  'jira': 'Jira',
  'calendly': 'Calendly',
  'zoom': 'Zoom',
  'typeform': 'Typeform',
  'docusign': 'DocuSign',
  'box': 'Box',
  'dropbox': 'Dropbox',

  // Developer & DevOps
  'github': 'GitHub',
  'gitlab': 'GitLab',
  'bitbucket': 'Bitbucket',
  'sentry': 'Sentry',
  'pagerduty': 'PagerDuty',
  'zendesk': 'Zendesk',
  'freshdesk': 'Freshdesk',
  'intercom': 'Intercom',
  'servicenow': 'ServiceNow',

  // Database & Storage
  'postgres': 'PostgreSQL',
  'mysql': 'MySQL',
  'mssql': 'SQL Server',
  'oracle': 'Oracle DB',
  'mongodb': 'MongoDB',
  'redis': 'Redis',
  'snowflake': 'Snowflake',
  'bigquery': 'BigQuery',
  'sqlite': 'SQLite',
  'supabase': 'Supabase',
  'elasticsearch': 'Elasticsearch',
  's3': 'AWS S3',
  'kafka': 'Apache Kafka',
  'rabbitmq': 'RabbitMQ',
  'mqtt': 'MQTT',

  // Finance & Commerce
  'stripe': 'Stripe',
  'shopify': 'Shopify',
  'quickbooks': 'QuickBooks',
  'xero': 'Xero',
  'workday': 'Workday',
  'sap': 'SAP',
}

function CustomNode({ id, data, selected }) {
  const meta = useWorkflowStore((s) => s.catalogIndex.get(data.node.type))
  const edges = useWorkflowStore((s) => s.edges)
  const status = useExecutionStore((s) => s.nodeStatuses[id])
  const preview = useExecutionStore((s) => s.runPreview[id])
  const openNodeEditor = useUiStore((s) => s.openNodeEditor)
  const workflowActive = useWorkflowStore((s) => s.workflow?.active)
  const canEditWorkflow = useWorkflowStore((s) => s.workflow?.permission !== 'view')
  const stepDataCount = useStepDataStore((s) => s.counts[id] || 0)
  const openStepData = useStepDataStore((s) => s.open)
  const runStep = useStepDataStore((s) => s.runNode)
  const runningStep = useStepDataStore((s) => s.runningNodeId === id)

  const [ctx, setCtx] = useState(null)
  const nodeRef = useRef(null)

  const settings = data.node.settings || {}
  const params = data.node.parameters || {}
  const rawType = data.node.type || ''
  const friendlyFallback = FRIENDLY_NODE_LABELS[rawType] ||
    (rawType.startsWith('flowsmith.')
      ? rawType.replace(/^flowsmith\./, '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
      : rawType.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()))
  const label = settings.label || meta?.display_name || friendlyFallback
  const accent =
    settings.color ||
    CATEGORY_COLORS[meta?.category] ||
    '#5b6472'

  const inputHandles = getNodeInputHandles(rawType, meta)
  const outputHandles = getNodeOutputHandles(rawType, meta, params)
  const nInputs = inputHandles.length
  const nOutputs = outputHandles.length

  const failed = status === 'failed' || status === 'error'
  const skipped = status === 'skipped'
  const running = status === 'running'
  const waiting = status === 'waiting' || status === 'waiting_approval'
  // A node is "next" when every parent has finished successfully/skipped and
  // this node has not started yet. Precompute its incoming parent ids once
  // per topology change instead of filtering the full edge list on every
  // execution-state update for every node.
  const parentIds = useMemo(() => (
    Array.isArray(edges)
      ? edges.filter((edge) => edge.target === id).map((edge) => edge.source)
      : []
  ), [edges, id])
  const isNext = useExecutionStore((s) => {
    if (!s.running || s.nodeStatuses[id] || !parentIds.length) return false
    return parentIds.every((parentId) => {
      const parentStatus = s.nodeStatuses[parentId]
      return parentStatus === 'success' || parentStatus === 'skipped'
    })
  })
  const showPreview =
    running ||
    waiting ||
    Boolean(
      preview &&
      (status === 'success' || status === 'failed' || status === 'skipped' || status === 'error') &&
      (preview.outputCount != null || preview.error || preview.durationMs != null || status === 'skipped')
    )
  const hasStepData = stepDataCount > 0

  // Derive dynamic subtitle (matching node configuration)
  let subtitle = ''
  let fullSubtitle = ''
  const nodeType = data.node.type || ''

  if (nodeType === 'http_request') {
    const m = params.method || 'GET'
    const u = params.url || ''
    fullSubtitle = u ? `${m}: ${u}` : m
    const cleanUrl = u.replace(/^https?:\/\//, '')
    subtitle = cleanUrl ? `${m}: ${cleanUrl.slice(0, 24)}${cleanUrl.length > 24 ? '…' : ''}` : m
  } else if (nodeType === 'flowsmith.data_load' || nodeType === 'data_load' || nodeType === 'csv' || nodeType === 'csv_parser' || nodeType === 'dataload') {
    if (params.file_name) {
      const fn = params.file_name
      fullSubtitle = `File: ${fn}`
      subtitle = fn.length > 20 ? `File: ${fn.slice(0, 18)}…` : `File: ${fn}`
    } else if (params.download_url) {
      const cleanUrl = params.download_url.replace(/^https?:\/\//, '')
      fullSubtitle = `URL: ${params.download_url}`
      subtitle = cleanUrl ? `URL: ${cleanUrl.slice(0, 20)}${cleanUrl.length > 20 ? '…' : ''}` : 'Download URL'
    } else if (params.file_path) {
      const parts = params.file_path.split(/[\\/]/)
      const base = parts[parts.length - 1] || params.file_path
      fullSubtitle = `Path: ${params.file_path}`
      subtitle = base.length > 20 ? `Path: ${base.slice(0, 18)}…` : `Path: ${base}`
    } else if (params.source_mode === 'upload') {
      subtitle = 'Upload File'
    } else if (params.source_mode === 'url') {
      subtitle = 'Download URL'
    } else if (params.source_mode === 'inline') {
      subtitle = 'Inline Data'
    } else {
      subtitle = 'DataLoad'
    }
  } else if (nodeType === 'salesforce') {
    const rawOp = params.operation || 'query'
    const OP_LABELS = {
      create: 'Create',
      create_record: 'Create',
      add_note: 'Add Note',
      update: 'Update',
      upsert: 'Create or Update',
      delete: 'Delete',
      get: 'Get',
      query: 'Get Many',
      get_many: 'Get Many',
      describe: 'Get Summary',
      search: 'Search',
      list: 'List Objects',
      bulk: 'Bulk Ingest',
      custom_api_call: 'Custom API',
      flow_invoke: 'Invoke Flow',
    }
    const op = OP_LABELS[rawOp] || rawOp.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
    let obj = params.object_name || params.resource || ''
    if (obj.toLowerCase() === 'record') {
      obj = 'Account'
    }
    subtitle = (obj && !op.toLowerCase().includes(obj.toLowerCase())) ? `${op}: ${obj}` : op
    fullSubtitle = subtitle
  } else if (nodeType === 'schedule') {
    subtitle = params.rule || params.cron || (params.interval ? `Every ${params.interval}` : 'Trigger')
  } else if (nodeType === 'webhook') {
    subtitle = params.httpMethod ? `${params.httpMethod}: /${params.path || ''}` : 'Inbound'
  } else if (nodeType === 'manual_trigger') {
    subtitle = 'Manual Run'
  } else if (nodeType === 'chat_trigger') {
    subtitle = 'Web Chat'
  } else if (nodeType === 'form_trigger') {
    subtitle = params.form_name ? `Form: ${params.form_name}` : 'Form Submit'
  } else if (nodeType === 'salesforce_trigger') {
    subtitle = params.event || params.object || 'Salesforce Event'
  } else if (nodeType === 'salesforce_poll_trigger') {
    subtitle = `${params.event_type || 'updated'}: ${params.object_name || 'Account'}`
  } else if (nodeType === 'google_sheets_trigger') {
    subtitle = params.event && params.event !== 'any' ? params.event : 'Sheet changes'
  } else if (nodeType === 'sftp_trigger') {
    subtitle = params.path ? `Watch: ${params.path}` : 'SFTP Watch'
  } else if (nodeType === 'error_trigger') {
    subtitle = 'On Failure'
  } else if (nodeType === 'rss_feed') {
    subtitle = params.url ? `Feed: ${params.url.replace(/^https?:\/\//, '').slice(0, 18)}…` : 'RSS Feed'
  } else if (nodeType === 'execute_workflow_trigger' || nodeType === 'sub_workflow_trigger' || nodeType === 'when_executed_by_another_workflow') {
    subtitle = 'Parent Workflow'
  } else if (nodeType === 'code') {
    subtitle = params.mode === 'runOnceForAllItems' ? 'Run once' : 'Run for each'
  } else if (nodeType === 'if_condition' || nodeType === 'if') {
    subtitle = params.left || params.operator ? `${params.left || 'x'} ${params.operator || '=='}` : 'Condition'
  } else if (nodeType === 'filter') {
    subtitle = params.field ? `Field: ${params.field}` : 'Filter'
  } else if (nodeType === 'switch') {
    subtitle = Array.isArray(params.rules) && params.rules.length > 0 ? `${params.rules.length} route(s)` : 'Branch'
  } else if (nodeType === 'loop' || nodeType === 'loop_over_items') {
    subtitle = params.batch_size ? `Batch: ${params.batch_size}` : 'Loop'
  } else if (nodeType === 'split' || nodeType === 'split_out') {
    subtitle = params.field ? `Split: ${params.field}` : 'Split Items'
  } else if (nodeType === 'merge') {
    subtitle = params.mode ? `Mode: ${params.mode}` : 'Merge Streams'
  } else if (nodeType === 'set_variable') {
    subtitle = params.variable_name || params.name ? `Var: ${params.variable_name || params.name}` : 'Set Variable'
  } else if (nodeType === 'set_data') {
    subtitle = 'Set values'
  } else if (nodeType === 'wait') {
    subtitle = params.duration || params.seconds ? `Wait: ${params.duration || params.seconds}s` : 'Delay'
  } else if (nodeType === 'stop_and_error') {
    subtitle = params.errorMessage ? `Error: ${params.errorMessage.slice(0, 18)}…` : 'Stop & Error'
  } else if (nodeType === 'compare_datasets') {
    subtitle = 'Compare Datasets'
  } else if (nodeType === 'database_query' || nodeType === 'postgres' || nodeType === 'mysql' || nodeType === 'mssql' || nodeType === 'oracle' || nodeType === 'sqlite' || nodeType === 'snowflake' || nodeType === 'bigquery') {
    subtitle = params.operation || (params.query ? 'SQL Query' : 'Database Query')
  } else if (nodeType === 'mongodb') {
    subtitle = params.collection ? `${params.operation || 'Find'}: ${params.collection}` : (params.operation || 'MongoDB')
  } else if (nodeType === 'redis') {
    subtitle = params.key ? `${params.operation || 'GET'}: ${params.key}` : (params.operation || 'Redis')
  } else if (nodeType === 's3') {
    subtitle = params.bucket_name ? `s3://${params.bucket_name}` : (params.operation || 'AWS S3')
  } else if (nodeType === 'send_email') {
    subtitle = params.toEmail || params.to || 'Email'
  } else if (nodeType === 'slack' || nodeType === 'telegram' || nodeType === 'discord' || nodeType === 'msteams') {
    subtitle = params.channel ? `#${params.channel.replace(/^#/, '')}` : (params.operation || 'Message')
  } else if (nodeType === 'gmail') {
    subtitle = params.operation ? `${params.operation}${params.to ? `: ${params.to}` : ''}` : 'Gmail'
  } else if (nodeType === 'google_sheets') {
    subtitle = params.operation ? `${params.operation}${params.sheetName ? `: ${params.sheetName}` : ''}` : 'Sheets'
  } else if (nodeType === 'google_calendar') {
    subtitle = params.operation || 'Calendar'
  } else if (nodeType === 'google_drive') {
    subtitle = params.operation || 'Drive'
  } else if (nodeType === 'hubspot') {
    subtitle = params.resource || params.operation || 'HubSpot'
  } else if (nodeType === 'dynamics_crm') {
    subtitle = params.operation ? `${params.operation} (${params.entity || 'records'})` : 'Dynamics 365'
  } else if (nodeType === 'stripe') {
    subtitle = params.resource ? `${params.operation || 'Manage'}: ${params.resource}` : 'Stripe API'
  } else if (nodeType === 'shopify') {
    subtitle = params.resource ? `${params.operation || 'Manage'}: ${params.resource}` : 'Shopify API'
  } else if (nodeType === 'jira') {
    subtitle = params.project_key ? `Proj: ${params.project_key}` : (params.operation || 'Jira Issue')
  } else if (nodeType === 'github') {
    subtitle = params.repo ? `Repo: ${params.repo}` : (params.operation || 'GitHub')
  } else if (nodeType === 'gitlab') {
    subtitle = params.project ? `Proj: ${params.project}` : (params.operation || 'GitLab')
  } else if (nodeType === 'zendesk') {
    subtitle = params.operation || 'Support Ticket'
  } else if (nodeType === 'notion') {
    subtitle = params.operation || 'Notion Page'
  } else if (nodeType === 'airtable') {
    subtitle = params.operation || 'Airtable'
  } else if (nodeType === 'ai_agent' || nodeType === 'llm' || nodeType === 'agent' || nodeType === 'openai' || nodeType === 'anthropic' || nodeType === 'gemini') {
    subtitle = params.model ? `Model: ${params.model}` : 'AI Model'
  } else if (nodeType === 'subworkflow' || nodeType === 'sub_workflow' || nodeType === 'execute_sub_workflow') {
    subtitle = params.workflow_id ? `Wf: ${params.workflow_id.slice(0, 8)}` : 'Subworkflow'
  } else {
    const op = params.operation || params.action || params.resource || params.model || params.query
    if (op && typeof op === 'string') {
      subtitle = op.length > 22 ? `${op.slice(0, 20)}…` : op.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
    } else {
      subtitle = meta?.category || 'Ready'
    }
  }
  if (!fullSubtitle) fullSubtitle = subtitle

  const handleContextMenu = useCallback((e) => {
    e.preventDefault()
    e.stopPropagation()
    const rect = nodeRef.current?.getBoundingClientRect()
    setCtx({
      x: e.clientX - (rect?.left || 0),
      y: e.clientY - (rect?.top || 0),
    })
  }, [])

  const updateNode = useWorkflowStore((s) => s.updateNode)
  const isPinned = data.node.pinned_data != null

  const handlePin = useCallback(() => {
    const lastResult = preview?.output_items || preview?.items || (preview?.outputCount ? [{ message: "mock output" }] : [{ id: 1, name: "Sample item" }])
    updateNode(id, { pinned_data: lastResult })
  }, [id, preview, updateNode])

  const handleUnpin = useCallback(() => {
    updateNode(id, { pinned_data: null })
  }, [id, updateNode])

  return (
    <div
      ref={nodeRef}
      className={`rf-node rf-node-wrapper cat-${(meta?.category || 'api').toLowerCase().replace(/[^a-z]+/g, '-')} status-${status || 'idle'} ${selected ? 'selected' : ''} ${failed ? 'has-error' : ''} ${running ? 'is-running' : ''} ${isNext ? 'is-next' : ''} ${!workflowActive ? 'is-draft' : ''}`}
      role="group"
      tabIndex={0}
      data-next={isNext ? 'true' : undefined}
      aria-label={`${label} node${status ? `, ${status}` : ''}${isNext ? ', next to run' : ''}`}
      onClick={(e) => {
        if (e.target.closest('.react-flow__handle')) return
        openNodeEditor(id)
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target !== nodeRef.current && e.target.closest('.react-flow__handle, button')) return
          e.preventDefault()
          openNodeEditor(id)
        }
      }}
      onContextMenu={handleContextMenu}
      title={meta?.description}
      style={{ '--node-accent': accent }}
    >
      {/* Modern Square Card */}
      <div className={`rf-node-card ${running ? 'running' : ''} ${failed ? 'error' : ''}`}>
        {/* Animated glowing border beam for running state */}
        {running && <div className="rf-node-running-beam" />}

        {inputHandles.map((h, i) => (
          <Handle
            key={`in-${h}`}
            id={h}
            type="target"
            position={Position.Left}
            className="rf-handle rf-handle-left"
            role="button"
            tabIndex={0}
            aria-label={`Input ${h} to ${label}`}
            title={`Input (${h})`}
            style={nInputs > 1 ? { top: `${((i + 1) / (nInputs + 1)) * 100}%` } : undefined}
          />
        ))}

        {/* Node identity */}
        <div className="rf-node-icon-wrap">
          <NodeIcon type={data.node.type} icon={settings.icon} size={30} color={accent} />
        </div>
        <div className="rf-node-info">
          <div className="rf-node-label" title={label}>{label}</div>
          {subtitle && <div className="rf-node-subtitle" title={fullSubtitle}>{subtitle}</div>}
        </div>

        {/* Status indicator dot with radar wave */}
        {status && (
          <span className={`status-dot status-${status}`}>
            {running && <span className="status-radar-ring" />}
          </span>
        )}

        {/* Pinned mock data badge */}
        {isPinned && (
          <span className="rf-node-pin-badge" title="Pinned Mock Data Active (live API calls bypassed)" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <line x1="12" y1="17" x2="12" y2="22" />
              <path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V17z" />
            </svg>
          </span>
        )}

        {/* Output Handles with branch labels for multi-outputs like If */}
        {outputHandles.map((h, i) => (
          <Fragment key={`out-frag-${h}`}>
            {nOutputs > 1 && (
              <span
                className={`rf-handle-label rf-handle-${h}`}
                style={{ top: `${((i + 1) / (nOutputs + 1)) * 100}%` }}
              >
                {h}
              </span>
            )}
            <Handle
              id={h}
              type="source"
              position={Position.Right}
              className="rf-handle rf-handle-right"
              role="button"
              tabIndex={0}
              aria-label={`Output ${h} from ${label}`}
              title={`Output (${h})`}
              style={nOutputs > 1 ? { top: `${((i + 1) / (nOutputs + 1)) * 100}%` } : undefined}
            />
          </Fragment>
        ))}
      </div>

      {/* Hover actions: Step Data (only when this step has stored runs) and
          Run step (only while the workflow is inactive/draft). */}
      {(hasStepData || !workflowActive) && canEditWorkflow && (
        <div className="rf-node-actions nodrag nopan">
          {hasStepData && (
            <button
              type="button"
              className="rf-node-action rf-node-action--data"
              title="View Step Data from recent runs"
              aria-label={`View Step Data for ${label}`}
              onClick={(e) => {
                e.stopPropagation()
                openStepData(id, label, data.node.type)
              }}
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
                <ellipse cx="12" cy="5" rx="8" ry="3" />
                <path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5" />
                <path d="M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" />
              </svg>
              <span>Step Data</span>
            </button>
          )}
          {!workflowActive && (
            <button
              type="button"
              className={`rf-node-action rf-node-action--run ${runningStep ? 'is-running' : ''}`}
              title={runningStep ? 'Running this step…' : 'Run this step once'}
              aria-label={`Run ${label} step`}
              disabled={runningStep}
              onClick={async (e) => {
                e.stopPropagation()
                const ok = await runStep(id, label, data.node.type)
                if (!ok) {
                  alert(`Run step failed: ${useStepDataStore.getState().runError || 'Unknown error'}`)
                }
              }}
            >
              {runningStep ? (
                <span className="rf-node-action-spinner" />
              ) : (
                <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor">
                  <polygon points="6 3 20 12 6 21 6 3" />
                </svg>
              )}
            </button>
          )}
        </div>
      )}

      {/* Execution chips */}
      {showPreview && (
        <div className="rf-node-preview">
          {running ? (
            <span className="preview-chip running-chip">
              <span className="running-spin-ring" />
              Running…
            </span>
          ) : waiting ? (
            <span className="preview-chip waiting-chip">
              <span className="preview-chip-waiting-dot" />
              Waiting…
            </span>
          ) : skipped ? (
            <span
              className="preview-chip skip"
              title={preview?.note || 'Skipped: No input data arrived from upstream; step was not executed.'}
            >
              ⊘ Skipped (No input)
            </span>
          ) : preview?.outputCount === 0 && !preview?.error ? (
            <span
              className="preview-chip stopped"
              title="Workflow stopped here: node produced 0 output items (no data to continue downstream)"
            >
              <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor" stroke="none" style={{ marginRight: 4, verticalAlign: -1 }}><rect width="18" height="18" x="3" y="3" rx="2"/></svg>Stopped (0 items)
            </span>
          ) : (
            preview?.outputCount != null && !preview?.error && (
              <span className="preview-chip out" title={`Outputs from last run: ${preview.outputCount} item(s)`}>
                ↦ {preview.outputCount}
              </span>
            )
          )}
          {!running && !waiting && preview?.durationMs != null && (
            <span className="preview-chip time">
              {preview.durationMs < 1000
                ? `${Math.round(preview.durationMs)}ms`
                : `${(preview.durationMs / 1000).toFixed(1)}s`}
            </span>
          )}
        </div>
      )}

      {isNext && (
        <div className="rf-node-preview">
          <span className="preview-chip next-chip">
            <span className="next-pulse-dot" />
            Next
          </span>
        </div>
      )}

      {failed && preview?.error && (
        <div className="rf-node-error" title={preview.error}>
          {String(preview.error).slice(0, 90)}
        </div>
      )}

      {ctx && (
        <ContextMenu
          x={ctx.x}
          y={ctx.y}
          nodeId={id}
          isPinned={isPinned}
          onPin={handlePin}
          onUnpin={handleUnpin}
          onClose={() => setCtx(null)}
        />
      )}
    </div>
  )
}

export default memo(CustomNode)
