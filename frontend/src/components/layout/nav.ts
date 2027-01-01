import {
  Activity,
  Bell,
  BrainCircuit,
  ClipboardCheck,
  Cloud,
  Crosshair,
  Database,
  FlaskConical,
  Globe2,
  History,
  LayoutDashboard,
  Newspaper,
  Radar,
  Search,
  Send,
  Server,
  Settings,
  ShieldCheck,
  Star,
  Target,
  Zap,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  end?: boolean;
  permission?: string;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    label: "Intelligence",
    items: [
      { label: "Overview", to: "/", icon: LayoutDashboard, end: true },
      { label: "Intelligence Feed", to: "/feed", icon: Newspaper },
      { label: "Breaking News", to: "/breaking", icon: Zap },
      { label: "Global Markets", to: "/markets", icon: Globe2 },
      { label: "Market Signals", to: "/signals", icon: Radar },
      { label: "Scalper Mode", to: "/scalper", icon: Crosshair },
      { label: "Stock Explorer", to: "/stocks", icon: Search },
      { label: "Watchlists", to: "/watchlists", icon: Star, permission: "watchlists:manage" },
    ],
  },
  {
    label: "AI Research",
    items: [
      { label: "Prediction Centre", to: "/predictions", icon: BrainCircuit },
      { label: "Model Laboratory", to: "/models", icon: FlaskConical },
      { label: "Colab Connection", to: "/colab", icon: Cloud },
      { label: "Backtesting", to: "/backtesting", icon: History },
      { label: "Accuracy Tracker", to: "/accuracy", icon: Target },
    ],
  },
  {
    label: "System",
    items: [
      { label: "Sources", to: "/sources", icon: Database },
      { label: "Connector Health", to: "/health", icon: Activity },
      { label: "Operations", to: "/operations", icon: Server, permission: "audit:read" },
      { label: "Admin Dashboard", to: "/admin", icon: ShieldCheck, permission: "users:manage" },
      { label: "Review Queue", to: "/review", icon: ClipboardCheck, permission: "events:manage" },
      { label: "Notifications", to: "/notifications", icon: Bell },
      { label: "Telegram", to: "/telegram", icon: Send },
      { label: "Settings", to: "/settings", icon: Settings },
    ],
  },
];

export const ALL_NAV_ITEMS = NAV_GROUPS.flatMap((group) => group.items);
