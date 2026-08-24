interface IconProps {
  className?: string
  size?: number
}

const defaultProps = {
  size: 18,
  className: "",
}

export const Icons = {
  House: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M2.5 7L9 2L15.5 7V15C15.5 15.5 15 16 14.5 16H3.5C3 16 2.5 15.5 2.5 15V7Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M6.5 16V9.5H11.5V16" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Layers: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M9 2L2 6L9 10L16 6L9 2Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M2 12L9 16L16 12" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M2 9L9 13L16 9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  BarChart: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M14 15V7" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M9 15V3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M4 15V10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  File: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M10 2H4.5C4 2 3.5 2.5 3.5 3V15C3.5 15.5 4 16 4.5 16H13.5C14 16 14.5 15.5 14.5 15V6.5L10 2Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M10 2V6.5H14.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Briefcase: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M15 5.5H3C2.5 5.5 2 6 2 6.5V14C2 14.5 2.5 15 3 15H15C15.5 15 16 14.5 16 14V6.5C16 6 15.5 5.5 15 5.5Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M12 5.5V4C12 3.5 11.5 3 11 3H7C6.5 3 6 3.5 6 4V5.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M2 9.5H16" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Pulse: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M2 9H4.5L6.5 4L9 14L11.5 6.5L13 9H16" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Gear: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <circle cx="9" cy="9" r="2.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M14.5 9C14.5 8.7 14.48 8.4 14.43 8.1L16 6.9L14.5 4.3L12.6 5C12.2 4.7 11.7 4.4 11.2 4.2L10.9 2H7.1L6.8 4.2C6.3 4.4 5.8 4.7 5.4 5L3.5 4.3L2 6.9L3.57 8.1C3.52 8.4 3.5 8.7 3.5 9C3.5 9.3 3.52 9.6 3.57 9.9L2 11.1L3.5 13.7L5.4 13C5.8 13.3 6.3 13.6 6.8 13.8L7.1 16H10.9L11.2 13.8C11.7 13.6 12.2 13.3 12.6 13L14.5 13.7L16 11.1L14.43 9.9C14.48 9.6 14.5 9.3 14.5 9Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Search: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <circle cx="8" cy="8" r="5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M15.5 15.5L12 12" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Plus: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M9 3V15" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M3 9H15" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  X: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M4 4L14 14" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M14 4L4 14" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Sparkle: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M9 2L10.5 6.5L15 8L10.5 9.5L9 14L7.5 9.5L3 8L7.5 6.5L9 2Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M14 12L14.75 14L16 14.75L14.75 15.5L14 17L13.25 15.5L12 14.75L13.25 14L14 12Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Bot: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <rect x="3" y="5" width="12" height="10" rx="2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <circle cx="6.5" cy="9.5" r="1" fill="currentColor"/>
      <circle cx="11.5" cy="9.5" r="1" fill="currentColor"/>
      <path d="M7 12H11" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M9 5V2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M7 2H11" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  User: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <circle cx="9" cy="5.5" r="3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M3 15.5C3 12.5 5.5 10 9 10C12.5 10 15 12.5 15 15.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Check: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M15 5L7 13L3 9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Alert: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M9 6V9.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <circle cx="9" cy="12" r="0.75" fill="currentColor"/>
      <path d="M8.13 2.5L2.13 13C1.93 13.35 2.18 13.8 2.58 13.8H15.42C15.82 13.8 16.07 13.35 15.87 13L9.87 2.5C9.67 2.15 9.33 2.15 9.13 2.5H8.13Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Moon: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M15.5 9.5C15.5 13.1 12.6 16 9 16C5.4 16 2.5 13.1 2.5 9.5C2.5 5.9 5.4 3 9 3C9.3 3 9.6 3 9.9 3.1C8.6 4.3 7.8 6 7.8 7.9C7.8 11.4 10.6 14.2 14.1 14.2C14.6 14.2 15 14.15 15.5 14.05C15.5 12.55 15.5 11 15.5 9.5Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Sun: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <circle cx="9" cy="9" r="3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M9 2V3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M9 14.5V16" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M2 9H3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M14.5 9H16" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M4.05 4.05L5.1 5.1" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M12.9 12.9L13.95 13.95" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M4.05 13.95L5.1 12.9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M12.9 5.1L13.95 4.05" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Send: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M16 2L8 10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M16 2L11 16L8 10L2 7L16 2Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  ChevronDown: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M4 6.5L9 11.5L14 6.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Clock: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <circle cx="9" cy="9" r="7" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M9 5V9L11.5 10.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Edit: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M12.5 2.5L15.5 5.5L5.5 15.5H2.5V12.5L12.5 2.5Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M10.5 4.5L13.5 7.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Link: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M7.5 10.5L10.5 7.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M11.5 12.5L13 11C14.1 9.9 14.1 8.1 13 7L11 5C9.9 3.9 8.1 3.9 7 5L5.5 6.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <path d="M6.5 5.5L5 7C3.9 8.1 3.9 9.9 5 11L7 13C8.1 14.1 9.9 14.1 11 13L12.5 11.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Toggle: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <rect x="2" y="5" width="14" height="8" rx="4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <circle cx="12" cy="9" r="2" fill="currentColor"/>
    </svg>
  ),

  ToggleOff: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <rect x="2" y="5" width="14" height="8" rx="4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <circle cx="6" cy="9" r="2" fill="currentColor"/>
    </svg>
  ),

  Filter: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M2 3.5H16L10.5 10V14.5L7.5 16V10L2 3.5Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),

  Target: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <circle cx="9" cy="9" r="7" stroke="currentColor" strokeWidth="1.4"/>
      <circle cx="9" cy="9" r="4" stroke="currentColor" strokeWidth="1.4"/>
      <circle cx="9" cy="9" r="1" fill="currentColor"/>
    </svg>
  ),

  Tag: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M2.5 9.5L2.5 3.5C2.5 3 3 2.5 3.5 2.5H9.5L15.5 8.5L9.5 15.5L2.5 9.5Z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
      <circle cx="6" cy="6" r="1" fill="currentColor"/>
    </svg>
  ),

  ChevronUp: ({ size = defaultProps.size, className = defaultProps.className }: IconProps) => (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" className={className} aria-hidden="true">
      <path d="M4.5 11L9 6.5L13.5 11" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  ),
}
