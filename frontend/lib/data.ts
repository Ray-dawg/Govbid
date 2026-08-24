export type Page = "overview" | "pipeline" | "analytics" | "documents" | "contracts" | "activity" | "settings"

export type Stage =
  | "discovered" 
  | "qualified" 
  | "decomposition" 
  | "drafting" 
  | "review" 
  | "ready" 
  | "submitted"

export type Priority = "CRITICAL" | "HIGH" | "MEDIUM" | "LOW"

export type Agent = 
  | "Ingestion Agent" 
  | "Qualification Agent" 
  | "Decomposer Agent" 
  | "Pricing Agent" 
  | "Architecture Agent" 
  | "Writer Agent" 
  | "Compliance Agent" 
  | null

export interface ActivityEntry {
  id: string
  type: "agent" | "human" | "system"
  agentName?: string
  action: string
  timestamp: string
}

export interface Document {
  id: string
  name: string
  status: "complete" | "pending"
}

export interface Bid {
  id: string
  solicitation: string
  title: string
  buyer: string
  department: string
  value: number
  stage: Stage
  score: number
  priority: Priority
  agent: Agent
  sectionsComplete: number
  sectionsTotal: number
  tags: string[]
  assignee: string | null
  assigneeInitials: string | null
  daysUntilDeadline: number
  analysis: string
  method: string
  naics: string
  classification: string
  activity: ActivityEntry[]
  documents: Document[]
}

export const stageInfo: Record<Stage, { label: string; description: string }> = {
  discovered: { label: "Discovered", description: "Ingested from CanadaBuys" },
  qualified: { label: "Qualified", description: "Go/No-Go approved" },
  decomposition: { label: "Decomposition", description: "Requirements extraction" },
  drafting: { label: "Drafting", description: "AI proposal generation" },
  review: { label: "Review", description: "Human validation" },
  ready: { label: "Ready to Submit", description: "Final compliance check" },
  submitted: { label: "Submitted", description: "Awaiting evaluation" },
}

export const stageOrder: Stage[] = [
  "discovered",
  "qualified",
  "decomposition",
  "drafting",
  "review",
  "ready",
  "submitted",
]

export const departments = ["SSC", "DND", "PHAC", "PSPC", "ESDC", "NRCan", "TBS", "CRA"]

export const bidsData: Bid[] = [
  {
    id: "1",
    solicitation: "EN578-240001/A",
    title: "Cloud Infrastructure Modernization",
    buyer: "Shared Services Canada",
    department: "SSC",
    value: 3800000,
    stage: "drafting",
    score: 88,
    priority: "HIGH",
    agent: "Writer Agent",
    sectionsComplete: 5,
    sectionsTotal: 14,
    tags: ["Cloud", "FedRAMP"],
    assignee: "Patrice Dubois",
    assigneeInitials: "PD",
    daysUntilDeadline: 18,
    analysis: "Strong alignment with SSC cloud-first mandate. Technical requirements match our GC Cloud competencies. Recommend emphasizing PBMM compliance and past SSC delivery experience.",
    method: "Competitive",
    naics: "541512",
    classification: "Protected B",
    activity: [
      { id: "a1", type: "agent", agentName: "Writer Agent", action: "Generated draft for Technical Approach section", timestamp: "2024-01-15 14:32" },
      { id: "a2", type: "human", action: "Reviewed and approved Executive Summary", timestamp: "2024-01-14 10:15" },
      { id: "a3", type: "agent", agentName: "Decomposer Agent", action: "Extracted 14 requirement sections from SOW", timestamp: "2024-01-12 09:00" },
    ],
    documents: [
      { id: "d1", name: "Technical Approach (Vol I)", status: "complete" },
      { id: "d2", name: "Past Performance (Vol II)", status: "pending" },
      { id: "d3", name: "Pricing Proposal (Vol III)", status: "pending" },
      { id: "d4", name: "Compliance Matrix", status: "complete" },
    ],
  },
  {
    id: "2",
    solicitation: "W7714-247891/A",
    title: "Cybersecurity Threat Monitoring",
    buyer: "Department of National Defence",
    department: "DND",
    value: 7200000,
    stage: "review",
    score: 71,
    priority: "CRITICAL",
    agent: "Compliance Agent",
    sectionsComplete: 17,
    sectionsTotal: 20,
    tags: ["Cyber", "Secret"],
    assignee: "Sarah Mitchell",
    assigneeInitials: "SM",
    daysUntilDeadline: 7,
    analysis: "High-value DND opportunity requiring Secret clearance. Win probability impacted by competitive pricing concerns. Recommend strengthening cyber threat intelligence differentiators.",
    method: "Competitive",
    naics: "541519",
    classification: "Secret",
    activity: [
      { id: "a1", type: "agent", agentName: "Compliance Agent", action: "Running final compliance matrix validation", timestamp: "2024-01-15 16:45" },
      { id: "a2", type: "human", action: "Approved security clearance documentation", timestamp: "2024-01-14 11:30" },
      { id: "a3", type: "agent", agentName: "Writer Agent", action: "Completed all technical sections", timestamp: "2024-01-13 15:20" },
    ],
    documents: [
      { id: "d1", name: "Technical Approach (Vol I)", status: "complete" },
      { id: "d2", name: "Past Performance (Vol II)", status: "complete" },
      { id: "d3", name: "Pricing Proposal (Vol III)", status: "complete" },
      { id: "d4", name: "Security Plan", status: "pending" },
      { id: "d5", name: "Compliance Matrix", status: "complete" },
    ],
  },
  {
    id: "3",
    solicitation: "HT426-240055/A",
    title: "Data Analytics Platform — PHAC",
    buyer: "Public Health Agency of Canada",
    department: "PHAC",
    value: 1950000,
    stage: "discovered",
    score: 94,
    priority: "MEDIUM",
    agent: "Ingestion Agent",
    sectionsComplete: 0,
    sectionsTotal: 10,
    tags: ["Analytics", "GC Cloud"],
    assignee: null,
    assigneeInitials: null,
    daysUntilDeadline: 45,
    analysis: "Excellent fit with our health analytics portfolio. High win probability based on past PHAC delivery. Recommend fast-tracking to qualification.",
    method: "Competitive",
    naics: "541511",
    classification: "Protected B",
    activity: [
      { id: "a1", type: "agent", agentName: "Ingestion Agent", action: "Imported opportunity from CanadaBuys feed", timestamp: "2024-01-15 08:00" },
      { id: "a2", type: "system", action: "Auto-tagged based on keyword analysis", timestamp: "2024-01-15 08:01" },
    ],
    documents: [],
  },
  {
    id: "4",
    solicitation: "EP099-240033/A",
    title: "PSPC Translation Management",
    buyer: "Public Services and Procurement Canada",
    department: "PSPC",
    value: 2400000,
    stage: "decomposition",
    score: 82,
    priority: "HIGH",
    agent: "Decomposer Agent",
    sectionsComplete: 0,
    sectionsTotal: 12,
    tags: ["NLP", "Bilingual"],
    assignee: "Patrice Dubois",
    assigneeInitials: "PD",
    daysUntilDeadline: 28,
    analysis: "Strong NLP and bilingual translation capabilities align well. PSPC relationship presents opportunity for follow-on work. Focus on machine translation accuracy metrics.",
    method: "Competitive",
    naics: "541930",
    classification: "Unclassified",
    activity: [
      { id: "a1", type: "agent", agentName: "Decomposer Agent", action: "Analyzing SOW requirements structure", timestamp: "2024-01-15 12:00" },
      { id: "a2", type: "human", action: "Approved Go/No-Go decision", timestamp: "2024-01-14 09:30" },
      { id: "a3", type: "agent", agentName: "Qualification Agent", action: "Completed qualification scoring", timestamp: "2024-01-13 14:00" },
    ],
    documents: [
      { id: "d1", name: "Requirements Analysis", status: "pending" },
    ],
  },
  {
    id: "5",
    solicitation: "EN578-240112/A",
    title: "IT Service Desk — ESDC",
    buyer: "Employment and Social Development Canada",
    department: "ESDC",
    value: 11200000,
    stage: "drafting",
    score: 66,
    priority: "HIGH",
    agent: "Writer Agent",
    sectionsComplete: 18,
    sectionsTotal: 24,
    tags: ["ITSM", "SBSA"],
    assignee: "Patrice Dubois",
    assigneeInitials: "PD",
    daysUntilDeadline: 21,
    analysis: "Large-scale ITSM opportunity. Competitive landscape includes major incumbents. Differentiate through AI-powered service desk automation and SBSA compliance experience.",
    method: "SBSA",
    naics: "541513",
    classification: "Protected A",
    activity: [
      { id: "a1", type: "agent", agentName: "Writer Agent", action: "Drafting Service Level Agreement section", timestamp: "2024-01-15 15:00" },
      { id: "a2", type: "agent", agentName: "Pricing Agent", action: "Completed cost model analysis", timestamp: "2024-01-14 16:30" },
      { id: "a3", type: "human", action: "Reviewed technical architecture", timestamp: "2024-01-13 11:00" },
    ],
    documents: [
      { id: "d1", name: "Technical Approach (Vol I)", status: "complete" },
      { id: "d2", name: "Management Approach (Vol II)", status: "complete" },
      { id: "d3", name: "Past Performance (Vol III)", status: "complete" },
      { id: "d4", name: "Pricing Proposal (Vol IV)", status: "pending" },
      { id: "d5", name: "SBSA Compliance", status: "pending" },
    ],
  },
  {
    id: "6",
    solicitation: "NR941-240008/A",
    title: "GIS Mapping Platform — NRCan",
    buyer: "Natural Resources Canada",
    department: "NRCan",
    value: 890000,
    stage: "discovered",
    score: 57,
    priority: "LOW",
    agent: "Ingestion Agent",
    sectionsComplete: 0,
    sectionsTotal: 8,
    tags: ["GIS", "Open Data"],
    assignee: null,
    assigneeInitials: null,
    daysUntilDeadline: 60,
    analysis: "Moderate fit with current capabilities. GIS expertise limited in-house. Consider partnering strategy or no-bid recommendation.",
    method: "Competitive",
    naics: "541370",
    classification: "Unclassified",
    activity: [
      { id: "a1", type: "agent", agentName: "Ingestion Agent", action: "Imported opportunity from CanadaBuys feed", timestamp: "2024-01-15 08:15" },
      { id: "a2", type: "system", action: "Flagged for qualification review", timestamp: "2024-01-15 08:16" },
    ],
    documents: [],
  },
  {
    id: "7",
    solicitation: "EP099-240091/A",
    title: "HR Case Management Modernization",
    buyer: "Treasury Board Secretariat",
    department: "TBS",
    value: 3100000,
    stage: "ready",
    score: 90,
    priority: "CRITICAL",
    agent: "Compliance Agent",
    sectionsComplete: 16,
    sectionsTotal: 16,
    tags: ["HR Tech", "Agile"],
    assignee: "Sarah Mitchell",
    assigneeInitials: "SM",
    daysUntilDeadline: 3,
    analysis: "All sections complete. Final compliance validation in progress. High confidence submission pending human sign-off on pricing and executive summary.",
    method: "Competitive",
    naics: "541511",
    classification: "Protected B",
    activity: [
      { id: "a1", type: "agent", agentName: "Compliance Agent", action: "Final document formatting complete", timestamp: "2024-01-15 17:00" },
      { id: "a2", type: "human", action: "Approved all technical sections", timestamp: "2024-01-15 14:00" },
      { id: "a3", type: "agent", agentName: "Writer Agent", action: "Completed executive summary revisions", timestamp: "2024-01-14 16:00" },
    ],
    documents: [
      { id: "d1", name: "Technical Approach (Vol I)", status: "complete" },
      { id: "d2", name: "Management Approach (Vol II)", status: "complete" },
      { id: "d3", name: "Past Performance (Vol III)", status: "complete" },
      { id: "d4", name: "Pricing Proposal (Vol IV)", status: "complete" },
      { id: "d5", name: "Compliance Matrix", status: "complete" },
    ],
  },
  {
    id: "8",
    solicitation: "EN578-230445/A",
    title: "Sustainable Energy Audit",
    buyer: "Natural Resources Canada",
    department: "NRCan",
    value: 1400000,
    stage: "submitted",
    score: 95,
    priority: "MEDIUM",
    agent: null,
    sectionsComplete: 9,
    sectionsTotal: 9,
    tags: ["Energy", "Net Zero"],
    assignee: "Patrice Dubois",
    assigneeInitials: "PD",
    daysUntilDeadline: -5,
    analysis: "Proposal submitted on schedule. Evaluation period estimated at 45-60 days. Strong technical proposal with innovative sustainability methodology.",
    method: "Competitive",
    naics: "541620",
    classification: "Unclassified",
    activity: [
      { id: "a1", type: "system", action: "Proposal submitted to CanadaBuys", timestamp: "2024-01-10 23:58" },
      { id: "a2", type: "human", action: "Final sign-off by Bid Manager", timestamp: "2024-01-10 22:30" },
      { id: "a3", type: "agent", agentName: "Compliance Agent", action: "Pre-submission validation passed", timestamp: "2024-01-10 20:00" },
    ],
    documents: [
      { id: "d1", name: "Technical Approach (Vol I)", status: "complete" },
      { id: "d2", name: "Past Performance (Vol II)", status: "complete" },
      { id: "d3", name: "Pricing Proposal (Vol III)", status: "complete" },
      { id: "d4", name: "Compliance Matrix", status: "complete" },
    ],
  },
  {
    id: "9",
    solicitation: "47065-240019/A",
    title: "SAP Migration Advisory — CRA",
    buyer: "Canada Revenue Agency",
    department: "CRA",
    value: 5600000,
    stage: "qualified",
    score: 76,
    priority: "MEDIUM",
    agent: "Qualification Agent",
    sectionsComplete: 0,
    sectionsTotal: 18,
    tags: ["SAP", "ERP"],
    assignee: "Patrice Dubois",
    assigneeInitials: "PD",
    daysUntilDeadline: 35,
    analysis: "SAP expertise required. Partnership with certified SAP partner recommended. CRA has stringent security requirements for financial systems.",
    method: "Competitive",
    naics: "541512",
    classification: "Protected B",
    activity: [
      { id: "a1", type: "human", action: "Go/No-Go approved with SAP partner", timestamp: "2024-01-15 10:00" },
      { id: "a2", type: "agent", agentName: "Qualification Agent", action: "Win probability analysis complete", timestamp: "2024-01-14 12:00" },
      { id: "a3", type: "agent", agentName: "Ingestion Agent", action: "Imported and parsed SOW", timestamp: "2024-01-12 08:30" },
    ],
    documents: [
      { id: "d1", name: "Partner Agreement", status: "pending" },
    ],
  },
]

export function formatCurrency(value: number): string {
  const abs = Math.abs(value)
  const sign = value < 0 ? "-" : ""
  if (abs >= 1000000) {
    return `${sign}$${(abs / 1000000).toFixed(1)}M`
  }
  if (abs >= 1000) {
    return `${sign}$${(abs / 1000).toFixed(0)}K`
  }
  return `${sign}$${abs}`
}

export function getTotalValue(bids: Bid[]): number {
  return bids.reduce((sum, bid) => sum + bid.value, 0)
}

export function getBidsByStage(bids: Bid[], stage: Stage): Bid[] {
  return bids.filter((bid) => bid.stage === stage)
}

export function getCriticalBids(bids: Bid[]): Bid[] {
  return bids.filter((bid) => bid.daysUntilDeadline > 0 && bid.daysUntilDeadline <= 14 && bid.stage !== "submitted")
}

export function getAvgWinScore(bids: Bid[]): number {
  if (bids.length === 0) return 0
  return Math.round(bids.reduce((sum, bid) => sum + bid.score, 0) / bids.length)
}

export function getPriorityColor(priority: string): string {
  switch (priority) {
    case "CRITICAL": return "text-warn"
    case "HIGH": return "text-ink80"
    case "MEDIUM": return "text-ink60"
    case "LOW": return "text-ink50"
    default: return "text-ink60"
  }
}
