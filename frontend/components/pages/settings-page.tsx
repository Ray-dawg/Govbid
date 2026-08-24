"use client"

import { useState } from "react"
import { Icons } from "@/components/icons"
import { useApp } from "@/app/page"
import { departments, bidsData, formatCurrency } from "@/lib/data"

// Collect all unique tags from bid data for suggestions
const allTags = Array.from(new Set(bidsData.flatMap(b => b.tags))).sort()

export function SettingsPage() {
  const { theme, setTheme, aiStrategy, setAIStrategy, bids, notifications, setNotifications, aiConfig, setAiConfig } = useApp()

  // Local state for adding new tags/keywords
  const [newTag, setNewTag] = useState("")
  const [newKeyword, setNewKeyword] = useState("")

  const handleAddTag = (tag: string) => {
    const trimmed = tag.trim()
    if (!trimmed) return
    if (aiStrategy.focusTags.some(t => t.toLowerCase() === trimmed.toLowerCase())) return
    setAIStrategy(prev => ({ ...prev, focusTags: [...prev.focusTags, trimmed], enabled: true }))
    setNewTag("")
  }

  const handleRemoveTag = (tag: string) => {
    setAIStrategy(prev => {
      const next = { ...prev, focusTags: prev.focusTags.filter(t => t !== tag) }
      if (!next.focusTags.length && !next.focusDepartments.length && !next.keywords.length && !next.minValue && !next.maxValue) {
        next.enabled = false
      }
      return next
    })
  }

  const handleToggleDepartment = (dept: string) => {
    setAIStrategy(prev => {
      const has = prev.focusDepartments.includes(dept)
      const next = {
        ...prev,
        focusDepartments: has
          ? prev.focusDepartments.filter(d => d !== dept)
          : [...prev.focusDepartments, dept],
      }
      if (next.focusDepartments.length > 0 || next.focusTags.length > 0 || next.keywords.length > 0 || next.minValue > 0 || next.maxValue > 0) {
        next.enabled = true
      } else {
        next.enabled = false
      }
      return next
    })
  }

  const handleAddKeyword = (kw: string) => {
    const trimmed = kw.trim()
    if (!trimmed) return
    if (aiStrategy.keywords.some(k => k.toLowerCase() === trimmed.toLowerCase())) return
    setAIStrategy(prev => ({ ...prev, keywords: [...prev.keywords, trimmed], enabled: true }))
    setNewKeyword("")
  }

  const handleRemoveKeyword = (kw: string) => {
    setAIStrategy(prev => {
      const next = { ...prev, keywords: prev.keywords.filter(k => k !== kw) }
      if (!next.focusTags.length && !next.focusDepartments.length && !next.keywords.length && !next.minValue && !next.maxValue) {
        next.enabled = false
      }
      return next
    })
  }

  const handleValueChange = (field: "minValue" | "maxValue", value: string) => {
    const num = value === "" ? 0 : parseInt(value.replace(/\D/g, ""), 10) || 0
    setAIStrategy(prev => {
      const next = { ...prev, [field]: num }
      if (next.focusDepartments.length > 0 || next.focusTags.length > 0 || next.keywords.length > 0 || next.minValue > 0 || next.maxValue > 0) {
        next.enabled = true
      } else {
        next.enabled = false
      }
      return next
    })
  }

  const handleClearStrategy = () => {
    setAIStrategy({ focusTags: [], focusDepartments: [], minValue: 0, maxValue: 0, keywords: [], enabled: false })
  }

  // Count how many active bids match the strategy
  const matchingBids = aiStrategy.enabled
    ? bids.filter(b => {
        if (b.stage === "submitted") return false
        let matched = false
        if (aiStrategy.focusTags.length > 0 && b.tags.some(t => aiStrategy.focusTags.some(ft => t.toLowerCase().includes(ft.toLowerCase())))) matched = true
        if (aiStrategy.focusDepartments.length > 0 && aiStrategy.focusDepartments.includes(b.department)) matched = true
        if (aiStrategy.keywords.length > 0 && aiStrategy.keywords.some(kw => b.title.toLowerCase().includes(kw.toLowerCase()))) matched = true
        if (aiStrategy.minValue > 0 && b.value >= aiStrategy.minValue) matched = true
        return matched
      })
    : []

  // Suggested tags that aren't already selected
  const suggestedTags = allTags.filter(t => !aiStrategy.focusTags.includes(t))

  return (
    <div className="flex flex-col gap-8 max-w-2xl">
      {/* AI Strategy — moved to top for prominence */}
      <section>
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2">
            <Icons.Target size={16} className="text-accent" />
            <h2 className="text-sm font-semibold text-ink90">AI Strategy</h2>
            {aiStrategy.enabled && (
              <span className="flex items-center gap-1 px-1.5 py-0.5 bg-ok/15 rounded text-[10px] text-ok font-medium">
                <span className="w-1.5 h-1.5 bg-ok rounded-full" />
                Active
              </span>
            )}
          </div>
          {aiStrategy.enabled && (
            <button
              onClick={handleClearStrategy}
              className="text-xs text-ink50 hover:text-warn transition-colors"
            >
              Clear all
            </button>
          )}
        </div>

        <p className="text-xs text-ink50 mb-4">
          Configure what kinds of bids the AI should prioritize. The copilot will evaluate opportunities against these preferences and recommend which to pursue.
        </p>

        {/* Focus Tags */}
        <div className="p-4 bg-card border border-ink15 rounded-md mb-3">
          <div className="flex items-center gap-2 mb-2">
            <Icons.Tag size={14} className="text-ink60" />
            <span className="text-sm font-medium text-ink90">Focus Tags</span>
          </div>
          <p className="text-xs text-ink50 mb-3">
            E.g., &quot;PPE&quot;, &quot;Cloud&quot;, &quot;Cyber&quot; — the AI will prioritize bids with these tags or categories
          </p>

          {/* Selected tags */}
          {aiStrategy.focusTags.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mb-3">
              {aiStrategy.focusTags.map(tag => (
                <span
                  key={tag}
                  className="flex items-center gap-1 px-2 py-1 bg-accent/15 text-accent text-xs font-medium rounded"
                >
                  {tag}
                  <button onClick={() => handleRemoveTag(tag)} className="hover:text-warn">
                    <Icons.X size={10} />
                  </button>
                </span>
              ))}
            </div>
          )}

          {/* Add new tag input */}
          <div className="flex gap-2">
            <input
              type="text"
              value={newTag}
              onChange={e => setNewTag(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); handleAddTag(newTag) } }}
              placeholder="Add a tag (e.g., PPE, SaaS, AI)..."
              className="flex-1 px-3 py-1.5 bg-ink10 border border-ink15 rounded text-sm text-ink90 placeholder:text-ink40 focus:outline-none focus:border-accent"
            />
            <button
              onClick={() => handleAddTag(newTag)}
              disabled={!newTag.trim()}
              className="px-3 py-1.5 bg-accent text-white text-xs font-medium rounded hover:bg-accent/90 transition-colors disabled:opacity-40"
            >
              Add
            </button>
          </div>

          {/* Suggested tags */}
          {suggestedTags.length > 0 && (
            <div className="mt-2">
              <span className="text-[10px] text-ink40 uppercase tracking-wide">Suggestions from pipeline:</span>
              <div className="flex flex-wrap gap-1 mt-1">
                {suggestedTags.map(tag => (
                  <button
                    key={tag}
                    onClick={() => handleAddTag(tag)}
                    className="px-2 py-0.5 bg-ink10 text-ink60 text-[11px] rounded hover:bg-ink15 hover:text-ink80 transition-colors"
                  >
                    + {tag}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Departments */}
        <div className="p-4 bg-card border border-ink15 rounded-md mb-3">
          <div className="flex items-center gap-2 mb-2">
            <Icons.Briefcase size={14} className="text-ink60" />
            <span className="text-sm font-medium text-ink90">Target Departments</span>
          </div>
          <p className="text-xs text-ink50 mb-3">
            Select which government departments to focus on
          </p>
          <div className="flex flex-wrap gap-2">
            {departments.map(dept => {
              const selected = aiStrategy.focusDepartments.includes(dept)
              return (
                <button
                  key={dept}
                  onClick={() => handleToggleDepartment(dept)}
                  className={`px-3 py-1.5 text-xs font-medium rounded border transition-colors ${
                    selected
                      ? "bg-accent/15 border-accent/30 text-accent"
                      : "bg-ink10 border-ink15 text-ink60 hover:border-ink30 hover:text-ink80"
                  }`}
                >
                  {dept}
                </button>
              )
            })}
          </div>
        </div>

        {/* Keywords */}
        <div className="p-4 bg-card border border-ink15 rounded-md mb-3">
          <div className="flex items-center gap-2 mb-2">
            <Icons.Search size={14} className="text-ink60" />
            <span className="text-sm font-medium text-ink90">Keywords</span>
          </div>
          <p className="text-xs text-ink50 mb-3">
            Match bids whose title contains these terms
          </p>

          {aiStrategy.keywords.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mb-3">
              {aiStrategy.keywords.map(kw => (
                <span
                  key={kw}
                  className="flex items-center gap-1 px-2 py-1 bg-accent/15 text-accent text-xs font-medium rounded"
                >
                  &quot;{kw}&quot;
                  <button onClick={() => handleRemoveKeyword(kw)} className="hover:text-warn">
                    <Icons.X size={10} />
                  </button>
                </span>
              ))}
            </div>
          )}

          <div className="flex gap-2">
            <input
              type="text"
              value={newKeyword}
              onChange={e => setNewKeyword(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); handleAddKeyword(newKeyword) } }}
              placeholder="Add keyword (e.g., cybersecurity, translation)..."
              className="flex-1 px-3 py-1.5 bg-ink10 border border-ink15 rounded text-sm text-ink90 placeholder:text-ink40 focus:outline-none focus:border-accent"
            />
            <button
              onClick={() => handleAddKeyword(newKeyword)}
              disabled={!newKeyword.trim()}
              className="px-3 py-1.5 bg-accent text-white text-xs font-medium rounded hover:bg-accent/90 transition-colors disabled:opacity-40"
            >
              Add
            </button>
          </div>
        </div>

        {/* Value Range */}
        <div className="p-4 bg-card border border-ink15 rounded-md mb-3">
          <div className="flex items-center gap-2 mb-2">
            <Icons.BarChart size={14} className="text-ink60" />
            <span className="text-sm font-medium text-ink90">Contract Value Range</span>
          </div>
          <p className="text-xs text-ink50 mb-3">
            Only prioritize bids within this value range (leave blank for no limit)
          </p>
          <div className="flex gap-3">
            <div className="flex-1">
              <label className="text-[10px] text-ink40 uppercase tracking-wide mb-1 block">Minimum ($)</label>
              <input
                type="text"
                value={aiStrategy.minValue || ""}
                onChange={e => handleValueChange("minValue", e.target.value)}
                placeholder="0"
                className="w-full px-3 py-1.5 bg-ink10 border border-ink15 rounded text-sm text-ink90 placeholder:text-ink40 focus:outline-none focus:border-accent font-mono"
              />
            </div>
            <div className="flex-1">
              <label className="text-[10px] text-ink40 uppercase tracking-wide mb-1 block">Maximum ($)</label>
              <input
                type="text"
                value={aiStrategy.maxValue || ""}
                onChange={e => handleValueChange("maxValue", e.target.value)}
                placeholder="No limit"
                className="w-full px-3 py-1.5 bg-ink10 border border-ink15 rounded text-sm text-ink90 placeholder:text-ink40 focus:outline-none focus:border-accent font-mono"
              />
            </div>
          </div>
        </div>

        {/* Strategy Preview */}
        {aiStrategy.enabled && (
          <div className="p-3 bg-ok/5 border border-ok/20 rounded-md">
            <div className="flex items-center gap-2 mb-1">
              <Icons.Check size={14} className="text-ok" />
              <span className="text-sm font-medium text-ok">Strategy Active</span>
            </div>
            <p className="text-xs text-ink60">
              {matchingBids.length} of {bids.filter(b => b.stage !== "submitted").length} active bids match your strategy.
              {matchingBids.length > 0 && (
                <> Top matches: {matchingBids.slice(0, 3).map(b => b.title).join(", ")}{matchingBids.length > 3 ? `, +${matchingBids.length - 3} more` : ""}</>
              )}
            </p>
            <p className="text-[10px] text-ink40 mt-1">
              Open the AI Copilot and ask &quot;Strategy Check&quot; to see the full evaluation.
            </p>
          </div>
        )}
      </section>

      {/* Appearance */}
      <section>
        <h2 className="text-sm font-semibold text-ink90 mb-3">Appearance</h2>
        <div className="flex gap-3">
          <button
            onClick={() => setTheme("dark")}
            aria-pressed={theme === "dark"}
            className={`flex flex-col items-center gap-2 px-6 py-4 rounded-md border transition-colors ${
              theme === "dark"
                ? "bg-accent/10 border-accent"
                : "bg-card border-ink15 hover:border-ink30"
            }`}
          >
            <Icons.Moon size={24} className={theme === "dark" ? "text-accent" : "text-ink60"} />
            <span className={`text-sm font-medium ${theme === "dark" ? "text-accent" : "text-ink70"}`}>
              Dark
            </span>
          </button>

          <button
            onClick={() => setTheme("light")}
            aria-pressed={theme === "light"}
            className={`flex flex-col items-center gap-2 px-6 py-4 rounded-md border transition-colors ${
              theme === "light"
                ? "bg-accent/10 border-accent"
                : "bg-card border-ink15 hover:border-ink30"
            }`}
          >
            <Icons.Sun size={24} className={theme === "light" ? "text-accent" : "text-ink60"} />
            <span className={`text-sm font-medium ${theme === "light" ? "text-accent" : "text-ink70"}`}>
              Light
            </span>
          </button>
        </div>
      </section>

      {/* Notifications */}
      <section>
        <h2 className="text-sm font-semibold text-ink90 mb-3">Notifications</h2>
        <div className="flex flex-col gap-2">
          <ToggleRow
            label="Deadline Alerts"
            description="Get notified when bids are within 14 days of deadline"
            checked={notifications.deadlineAlerts}
            onChange={(v) => setNotifications(prev => ({ ...prev, deadlineAlerts: v }))}
          />
          <ToggleRow
            label="Agent Completion"
            description="Notify when an AI agent finishes a task"
            checked={notifications.agentCompletion}
            onChange={(v) => setNotifications(prev => ({ ...prev, agentCompletion: v }))}
          />
          <ToggleRow
            label="Email Digest"
            description="Daily pipeline summary via email"
            checked={notifications.emailDigest}
            onChange={(v) => setNotifications(prev => ({ ...prev, emailDigest: v }))}
          />
        </div>
      </section>

      {/* AI Configuration */}
      <section>
        <h2 className="text-sm font-semibold text-ink90 mb-3">AI Configuration</h2>
        <div className="flex flex-col gap-2">
          <ToggleRow
            label="Human-in-the-Loop"
            description="Require human approval at all critical checkpoints"
            checked={aiConfig.humanInTheLoop}
            onChange={(v) => setAiConfig(prev => ({ ...prev, humanInTheLoop: v }))}
          />
          <ToggleRow
            label="Auto-Qualification"
            description="Allow AI to auto-qualify bids with score above 85%"
            checked={aiConfig.autoQualification}
            onChange={(v) => setAiConfig(prev => ({ ...prev, autoQualification: v }))}
          />
          <ToggleRow
            label="Auto-Submit"
            description="Allow submission without final human sign-off (not recommended)"
            checked={aiConfig.autoSubmit}
            onChange={(v) => setAiConfig(prev => ({ ...prev, autoSubmit: v }))}
            warning
          />
        </div>
      </section>

      {/* Data Sources */}
      <section>
        <h2 className="text-sm font-semibold text-ink90 mb-3">Data Sources</h2>
        <div className="flex flex-col gap-2">
          <DataSourceRow
            name="CanadaBuys"
            description="Primary opportunity source"
            status="connected"
          />
          <DataSourceRow
            name="PSPC Award Data"
            description="Historical contract award intelligence"
            status="connected"
          />
          <DataSourceRow
            name="Security Profiles"
            description="PBMM, Secret, reliability clearance data"
            status="configured"
          />
          <DataSourceRow
            name="API Keys"
            description="CanadaBuys API and internal access"
            status="3 active"
          />
        </div>
      </section>
    </div>
  )
}

function ToggleRow({
  label,
  description,
  checked,
  onChange,
  warning,
}: {
  label: string
  description: string
  checked: boolean
  onChange: (value: boolean) => void
  warning?: boolean
}) {
  return (
    <div className="flex items-center justify-between p-3 bg-card border border-ink15 rounded-md">
      <div className="flex flex-col gap-0.5">
        <span className={`text-sm font-medium ${warning ? "text-warn" : "text-ink90"}`}>
          {label}
        </span>
        <span className="text-xs text-ink60">{description}</span>
      </div>
      <button
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={() => onChange(!checked)}
        className={`relative w-10 h-5 rounded-full transition-colors ${
          checked ? "bg-accent" : "bg-ink30"
        }`}
      >
        <span
          className={`absolute top-0.5 w-4 h-4 bg-white rounded-full shadow transition-transform ${
            checked ? "translate-x-5" : "translate-x-0.5"
          }`}
        />
      </button>
    </div>
  )
}

function DataSourceRow({
  name,
  description,
  status,
}: {
  name: string
  description: string
  status: string
}) {
  const isConnected = status === "connected"
  const isConfigured = status === "configured"

  return (
    <div className="flex items-center justify-between p-3 bg-card border border-ink15 rounded-md">
      <div className="flex flex-col gap-0.5">
        <span className="text-sm font-medium text-ink90">{name}</span>
        <span className="text-xs text-ink60">{description}</span>
      </div>
      <span
        className={`px-2 py-1 text-xs font-medium rounded ${
          isConnected
            ? "bg-ok/15 text-ok"
            : isConfigured
            ? "bg-accent/15 text-accent"
            : "bg-ink20 text-ink60"
        }`}
      >
        {status.charAt(0).toUpperCase() + status.slice(1)}
      </span>
    </div>
  )
}
