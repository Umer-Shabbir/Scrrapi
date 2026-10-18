// Persistent shell: Shell/TopBar + Shell/Sidebar (neobrutalist Figma system,
// page "02 — App Shell", nodes 35:2 / 37:47) + routed page. Drawn once here,
// never redrawn per screen, per the Figma component doc on Shell/TopBar.
//
// Sidebar only lists routes that exist today (Jobs/Categories/Locations/
// Templates/Settings/Account) rather than the full 23-screen nav table in the
// design -- the rest are future screen cycles, and a nav item with no route
// behind it is a dead link.

import { useEffect, useState } from "react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import DarkModeIcon from "@mui/icons-material/DarkMode";
import LightModeIcon from "@mui/icons-material/LightMode";
import LogoutIcon from "@mui/icons-material/Logout";
import KeyboardDoubleArrowLeftSharpIcon from "@mui/icons-material/KeyboardDoubleArrowLeftSharp";
import KeyboardDoubleArrowRightSharpIcon from "@mui/icons-material/KeyboardDoubleArrowRightSharp";
import MenuIcon from "@mui/icons-material/Menu";
import SearchIcon from "@mui/icons-material/Search";
import DashboardOutlinedIcon from "@mui/icons-material/DashboardOutlined";
import TravelExploreOutlinedIcon from "@mui/icons-material/TravelExploreOutlined";
import DescriptionIcon from "@mui/icons-material/Description";
import ScheduleIcon from "@mui/icons-material/Schedule";
import LayersIcon from "@mui/icons-material/Layers";
import BlockIcon from "@mui/icons-material/Block";
import AccountTreeIcon from "@mui/icons-material/AccountTree";
import AlternateEmailIcon from "@mui/icons-material/AlternateEmail";
import BarChartIcon from "@mui/icons-material/BarChart";
import DraftsIcon from "@mui/icons-material/Drafts";
import ForumIcon from "@mui/icons-material/Forum";
import InboxIcon from "@mui/icons-material/Inbox";
import SettingsApplicationsIcon from "@mui/icons-material/SettingsApplications";
import DnsIcon from "@mui/icons-material/Dns";
import ExtensionIcon from "@mui/icons-material/Extension";
import GroupIcon from "@mui/icons-material/Group";
import VpnKeyIcon from "@mui/icons-material/VpnKey";
import FactCheckIcon from "@mui/icons-material/FactCheck";
import MonitorHeartIcon from "@mui/icons-material/MonitorHeart";
import TuneIcon from "@mui/icons-material/Tune";
import PersonIcon from "@mui/icons-material/Person";
import type { SvgIconComponent } from "@mui/icons-material";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { useColorMode } from "../ColorModeContext";
import OnboardingFlow from "./OnboardingFlow";
import { color, font, shadow, mq, scrim } from "../theme/neobrutalist";
import { useMediaQuery } from "../hooks/useMediaQuery";
import type { JobStats } from "../types";

// Cross-cutting #4 (SCREENLIST.md): at <=768px the sidebar must collapse
// behind a hamburger trigger and open as a scrimmed overlay drawer instead
// of squeezing the 250px rail into the viewport -- confirmed against the
// live Figma 768 dashboard frame (node 175:7021), which shows a single
// Button/Icon hamburger in TopBar's left slot and no persistent rail at all.
const MOBILE_BREAKPOINT = mq.mobile;
// Between mobile and desktop, the rail stays mounted but narrows to
// icon-only (no labels/badges) -- same tradeoff Figma's 1024 dashboard frame
// makes rather than squeezing the full 250px rail into a tablet viewport.
const TABLET_BREAKPOINT = mq.tablet;

interface NavItem {
  label: string;
  to: string;
  group: "RUN" | "DATA" | "AUTOMATION" | "ADMIN";
  badge?: number;
  /** Anchors the product tour (First-run / Compliance, SCREENLIST.md §22)
   * to this nav item's real DOM position, read via getBoundingClientRect --
   * not a fixed pixel offset, so a callout still lands on its target if the
   * sidebar ever reflows. */
  tourAnchor?: "dashboard" | "scraper" | "templates" | "schedules" | "suppression" | "proxies" | "integrations" | "team" | "settings";
  /** Cross-cutting #1: nav icons were rendering as blank placeholder squares
   * sitewide -- a real 17px outline icon per item, not a Figma-matching
   * blank box. */
  icon: SvgIconComponent;
}

function useNavItems(): NavItem[] {
  const { user } = useAuth();
  const statsQuery = useQuery({
    queryKey: ["jobs", "stats"],
    queryFn: () => api.get<JobStats>("/api/jobs/stats"),
    enabled: !!user,
    refetchInterval: 15000,
    staleTime: 10000,
  });
  const runningCount = statsQuery.data?.jobsRunning ?? 0;

  return [
    { label: "Dashboard", to: "/", group: "RUN", tourAnchor: "dashboard", icon: DashboardOutlinedIcon },
    { label: "Scraper", to: "/scraper", group: "RUN", badge: runningCount > 0 ? runningCount : undefined, tourAnchor: "scraper", icon: TravelExploreOutlinedIcon },
    { label: "Job Templates", to: "/templates", group: "RUN", tourAnchor: "templates", icon: DescriptionIcon },
    { label: "Schedules", to: "/schedules", group: "RUN", tourAnchor: "schedules", icon: ScheduleIcon },
    { label: "All Leads", to: "/lead-sets", group: "DATA", icon: LayersIcon },
    { label: "Suppression", to: "/suppression", group: "DATA", tourAnchor: "suppression", icon: BlockIcon },
    { label: "Flows", to: "/automations", group: "AUTOMATION", icon: AccountTreeIcon },
    { label: "Reports", to: "/automations/reports", group: "AUTOMATION", icon: BarChartIcon },
    { label: "Inbox", to: "/automations/inbox", group: "AUTOMATION", icon: InboxIcon },
    { label: "Follow-Up Tasks", to: "/automations/tasks", group: "AUTOMATION", icon: ForumIcon },
    { label: "Connected Accounts", to: "/automations/accounts", group: "AUTOMATION", icon: AlternateEmailIcon },
    { label: "Email Templates", to: "/automations/templates", group: "AUTOMATION", icon: DraftsIcon },
    { label: "Keys & Alerts", to: "/automations/settings", group: "AUTOMATION", icon: SettingsApplicationsIcon },
    { label: "Proxies", to: "/proxies", group: "ADMIN", tourAnchor: "proxies", icon: DnsIcon },
    { label: "Integrations", to: "/integrations", group: "ADMIN", tourAnchor: "integrations", icon: ExtensionIcon },
    { label: "Team", to: "/team", group: "ADMIN", tourAnchor: "team", icon: GroupIcon },
    { label: "API Keys", to: "/api-keys", group: "ADMIN", icon: VpnKeyIcon },
    { label: "Audit", to: "/audit", group: "ADMIN", icon: FactCheckIcon },
    { label: "System", to: "/system", group: "ADMIN", icon: MonitorHeartIcon },
    { label: "Settings", to: "/settings", group: "ADMIN", tourAnchor: "settings", icon: TuneIcon },
    { label: "Account", to: "/account", group: "ADMIN", icon: PersonIcon },
  ];
}

// Results and Export are both job-scoped drill-downs (`/results/:jobId`,
// `/export/:jobId`) with no job-independent route to point a top-level nav
// item at -- same reason Results has none either. Figma's Nav column lists
// both anyway (the design assumes a job-list-aware nav Section this app
// doesn't have yet); adding a nav item that 404s without a jobId would be
// worse than the gap.

function Brand({ size = "md" }: { size?: "md" | "sm" }) {
  const mark = size === "sm" ? 20 : 36;
  const wrap = size === "sm" ? 21.981 : 39.566;
  const text = size === "sm" ? 18 : 24;
  return (
    <div style={{ display: "flex", alignItems: "center", gap: size === "sm" ? 8 : 12 }}>
      <div style={{ width: wrap, height: wrap, display: "grid", placeItems: "center" }}>
        <div style={{ transform: "rotate(6deg)" }}>
          <div style={{ width: mark, height: mark, background: color.yellow, border: `3px solid ${color.ink}` }} />
        </div>
      </div>
      <span style={{ fontFamily: font.head, fontSize: text, color: color.ink, whiteSpace: "nowrap" }}>
        MAPSCRAPE
      </span>
    </div>
  );
}

function TopBar({ showMenuButton, isMobile, onMenuClick }: { showMenuButton: boolean; isMobile: boolean; onMenuClick: () => void }) {
  const { user, signOut } = useAuth();
  const { mode, toggle } = useColorMode();

  return (
    <div
      style={{
        position: "sticky",
        top: 0,
        zIndex: 999,
        height: 64,
        borderBottom: `3px solid ${color.ink}`,
        background: color.white,
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        padding: isMobile ? "0 12px" : "0 24px",
        gap: isMobile ? 8 : 24,
        flexShrink: 0,
        overflow: "hidden",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        {showMenuButton && (
          <button
            type="button"
            onClick={onMenuClick}
            title="Open navigation menu"
            aria-label="Open navigation menu"
            className="neo-icon-btn"
            style={{
              width: 32,
              height: 32,
              border: `3px solid ${color.ink}`,
              background: color.white,
              color: color.ink,
              display: "grid",
              placeItems: "center",
              cursor: "pointer",
              flexShrink: 0,
            }}
          >
            <MenuIcon sx={{ fontSize: 17 }} />
          </button>
        )}
        <Brand size="sm" />
      </div>

      <div style={{ flex: 1, maxWidth: 480, minWidth: 0 }} />

      <div style={{ display: "flex", alignItems: "center", gap: isMobile ? 10 : 20, minWidth: 0 }}>
        <button
          type="button"
          onClick={toggle}
          aria-label={`Switch to ${mode === "dark" ? "light" : "dark"} mode`}
          aria-pressed={mode === "dark"}
          title={`Switch to ${mode === "dark" ? "light" : "dark"} mode`}
          className="neo-icon-btn"
          style={{
            width: 32,
            height: 32,
            border: `3px solid ${color.ink}`,
            background: color.white,
            color: color.ink,
            display: "grid",
            placeItems: "center",
            cursor: "pointer",
          }}
        >
          {mode === "dark" ? <LightModeIcon sx={{ fontSize: 17 }} /> : <DarkModeIcon sx={{ fontSize: 17 }} />}
        </button>

        <button
          type="button"
          onClick={signOut}
          title={user ? `Sign out (${user.email})` : "Sign out"}
          aria-label={user ? `Sign out ${user.email}` : "Sign out"}
          className="neo-btn-liftable"
          style={{
            height: 32,
            width: isMobile ? 32 : undefined,
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 6,
            padding: isMobile ? 0 : "0 12px",
            border: `3px solid ${color.ink}`,
            background: color.white,
            boxShadow: `2px 2px 0px 0px ${color.ink}`,
            ["--neo-shadow-hover" as string]: `3px 3px 0px 0px ${color.ink}`,
            ["--neo-press-x" as string]: "2px",
            ["--neo-press-y" as string]: "2px",
            color: color.ink,
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 12,
            letterSpacing: "0.36px",
            textTransform: "uppercase",
            whiteSpace: "nowrap",
            cursor: "pointer",
            flexShrink: 0,
            boxSizing: "border-box",
          }}
        >
          <LogoutIcon sx={{ fontSize: isMobile ? 17 : 16 }} />
          {!isMobile && <span>Sign out</span>}
        </button>
      </div>
    </div>
  );
}

const SIDEBAR_COLLAPSED_KEY = "neo_sidebar_collapsed_groups";
const SIDEBAR_RAIL_KEY = "neo_sidebar_rail_collapsed";
const DEFAULT_COLLAPSED_GROUPS: NavItem["group"][] = ["AUTOMATION", "ADMIN"];

function loadCollapsedGroups(): Set<NavItem["group"]> {
  try {
    const raw = localStorage.getItem(SIDEBAR_COLLAPSED_KEY);
    if (raw === null) return new Set(DEFAULT_COLLAPSED_GROUPS);
    const parsed = JSON.parse(raw);
    return new Set(Array.isArray(parsed) ? parsed : DEFAULT_COLLAPSED_GROUPS);
  } catch {
    return new Set(DEFAULT_COLLAPSED_GROUPS);
  }
}

function isWideTableRoute(pathname: string): boolean {
  return pathname.startsWith("/results");
}

function Sidebar({
  isMobile,
  isTablet,
  open,
  railCollapsed,
  onToggleRail,
  onClose,
}: {
  isMobile: boolean;
  isTablet: boolean;
  open: boolean;
  railCollapsed: boolean;
  onToggleRail: () => void;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const items = useNavItems();
  const [collapsedGroups, setCollapsedGroups] = useState<Set<NavItem["group"]>>(loadCollapsedGroups);
  const [search, setSearch] = useState("");
  const query = search.trim().toLowerCase();

  const isActive = (to: string) => {
    if (to === "/") return pathname === "/";
    if (to === "/automations") {
      return pathname === "/automations" || /^\/(marketing\/)?automations\/[^/]+\/editor/.test(pathname);
    }
    return pathname.startsWith(to);
  };

  const groups: NavItem["group"][] = ["RUN", "DATA", "AUTOMATION", "ADMIN"];

  // Update browser tab title on navigation without silently mutating the
  // user's persisted sidebar group expansion state (T9).
  useEffect(() => {
    const activeItem = items.find((item) => isActive(item.to));
    document.title = activeItem ? `${activeItem.label} — MAPSCRAPE` : "MAPSCRAPE";
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathname]);

  const toggleGroup = (group: NavItem["group"]) => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(group)) next.delete(group);
      else next.add(group);
      try {
        localStorage.setItem(SIDEBAR_COLLAPSED_KEY, JSON.stringify([...next]));
      } catch {
        // Ignore storage quota errors
      }
      return next;
    });
  };

  const go = (to: string) => {
    navigate(to);
    if (isMobile || (isTablet && open)) {
      setSearch("");
      onClose();
    }
  };

  const asDrawer = isMobile || (isTablet && open);
  // Mobile: render as a fixed-position overlay drawer with the same 70%-ink
  // scrim convention LeadDetailDrawer already uses (rule #7: reuse before
  // duplication), not a second squeezed-in-place rail. Unmounted entirely
  // when closed so it can't intercept clicks or show up in the tab order.
  if (isMobile && !open) return null;

  // Tablet (>768px, <=1024px): rail stays mounted and narrows to icon-only
  // when collapsed, and expands to a full labelled overlay drawer with search
  // & groups when the TopBar menu button is clicked. On desktop, railCollapsed
  // toggles the 64px icon rail (T9) so wide tables get +184px of space.
  const iconOnly = !asDrawer && (isTablet ? !open : railCollapsed);

  const showTopHeader = asDrawer || !iconOnly || (!isMobile && !isTablet);

  const rail = (
    <nav
      aria-label="Main navigation"
      // Only the overlay drawer slides in -- the desktop rail is
      // always-mounted chrome, sliding it in on every app load would just be
      // motion for its own sake.
      className={`neo-sidebar-rail ${asDrawer ? "neo-slide-enter" : ""}`}
      style={{
        width: iconOnly ? 64 : 250,
        flexShrink: 0,
        borderRight: `3px solid ${color.ink}`,
        background: color.bg,
        display: "flex",
        flexDirection: "column",
        overflow: "hidden",
        transition: "width 160ms cubic-bezier(0.2, 0, 0, 1)",
        ...(asDrawer
          ? {
              position: "fixed" as const,
              top: 0,
              left: 0,
              bottom: 0,
              zIndex: 1001,
              boxShadow: shadow.lg,
              ["--neo-slide-from" as string]: "translateX(-100%)",
            }
          : {
              position: "sticky" as const,
              top: 64,
              height: "calc(100vh - 64px)",
              boxSizing: "border-box" as const,
              alignSelf: "flex-start",
            }),
      }}
    >
      {showTopHeader && (
        <div
          style={{
            flexShrink: 0,
            padding: iconOnly ? "10px 8px" : "10px 12px",
            borderBottom: `2px solid ${color.rule}`,
            background: color.bg,
          }}
        >
          {asDrawer && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                paddingBottom: 10,
                marginBottom: 10,
                borderBottom: `2px solid ${color.rule}`,
              }}
            >
              <Brand size="sm" />
              <button
                type="button"
                onClick={onClose}
                aria-label="Close navigation menu"
                title="Close navigation menu"
                style={{
                  width: 28,
                  height: 28,
                  border: `2px solid ${color.ink}`,
                  background: color.white,
                  color: color.ink,
                  cursor: "pointer",
                  fontWeight: 700,
                  fontSize: 13,
                  display: "grid",
                  placeItems: "center",
                }}
              >
                ✕
              </button>
            </div>
          )}
          {(!iconOnly || (!isMobile && !isTablet)) && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 6,
              }}
            >
              {!iconOnly && (
                <div style={{ position: "relative", flex: 1, minWidth: 0 }}>
                  <SearchIcon
                    sx={{
                      fontSize: 15,
                      color: color.ink60,
                      position: "absolute",
                      left: 8,
                      top: "50%",
                      transform: "translateY(-50%)",
                      pointerEvents: "none",
                    }}
                  />
                  <input
                    type="search"
                    id="neo-sidebar-menu-filter"
                    name="neo_sidebar_menu_filter"
                    autoComplete="off"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    data-lpignore="true"
                    data-1p-ignore="true"
                    data-form-type="other"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") setSearch("");
                    }}
                    placeholder="Search menu..."
                    aria-label="Search sidebar menu"
                    style={{
                      width: "100%",
                      height: 32,
                      boxSizing: "border-box",
                      border: `2px solid ${color.ink}`,
                      background: color.white,
                      padding: query ? "0 26px 0 28px" : "0 8px 0 28px",
                      fontFamily: font.body,
                      fontSize: 12,
                      color: color.ink,
                      outline: "none",
                    }}
                  />
                  {query && (
                    <button
                      type="button"
                      onClick={() => setSearch("")}
                      aria-label="Clear menu search"
                      title="Clear menu search"
                      style={{
                        position: "absolute",
                        right: 3,
                        top: "50%",
                        transform: "translateY(-50%)",
                        width: 24,
                        height: 24,
                        display: "grid",
                        placeItems: "center",
                        border: "none",
                        background: "transparent",
                        padding: 0,
                        cursor: "pointer",
                        fontSize: 11,
                        lineHeight: 1,
                        color: color.ink60,
                      }}
                    >
                      ✕
                    </button>
                  )}
                </div>
              )}
              {!isMobile && !isTablet && (
                <button
                  type="button"
                  onClick={onToggleRail}
                  aria-label={iconOnly ? "Expand sidebar" : "Collapse sidebar to icon rail"}
                  aria-pressed={iconOnly}
                  title={iconOnly ? "Expand sidebar" : "Collapse sidebar"}
                  className="neo-sidebar-toggle"
                  style={{
                    width: iconOnly ? "100%" : 32,
                    height: 32,
                    flexShrink: 0,
                    display: "grid",
                    placeItems: "center",
                    cursor: "pointer",
                    boxSizing: "border-box",
                    padding: 0,
                  }}
                >
                  {iconOnly ? (
                    <KeyboardDoubleArrowRightSharpIcon sx={{ fontSize: 18 }} />
                  ) : (
                    <KeyboardDoubleArrowLeftSharpIcon sx={{ fontSize: 18 }} />
                  )}
                </button>
              )}
            </div>
          )}
        </div>
      )}

      <div
        className="neo-sidebar-scroll"
        style={{
          flex: 1,
          minHeight: 0,
          display: "flex",
          flexDirection: "column",
          gap: 2,
          padding: iconOnly ? "10px 8px 16px" : "10px 12px 20px",
        }}
      >

      {(() => {
        const filteredItems = query
          ? items.filter(
              (item) =>
                item.label.toLowerCase().includes(query) ||
                item.group.toLowerCase().includes(query),
            )
          : items;

        if (!iconOnly && query && filteredItems.length === 0) {
          return (
            <p
              style={{
                margin: "8px 4px 0",
                fontFamily: font.body,
                fontSize: 12,
                color: color.ink60,
              }}
            >
              No matching menu items
            </p>
          );
        }

        return groups.map((group) => {
          const groupItems = filteredItems.filter((item) => item.group === group);
          if (groupItems.length === 0) return null;
          // Auto-expand groups while searching so matching items are never hidden.
          const isCollapsed = !iconOnly && !query && collapsedGroups.has(group);
          return (
            <div key={group} className="neo-sidebar-group" style={{ display: "flex", flexDirection: "column", gap: 2, marginTop: group !== "RUN" ? 10 : 0 }}>
              {!iconOnly && (
                <button
                  type="button"
                  onClick={() => toggleGroup(group)}
                  aria-expanded={!isCollapsed}
                  className="neo-sidebar-group-label"
                  style={{
                    margin: "0 0 2px",
                    padding: "4px 6px",
                    minHeight: 32,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    border: "none",
                    background: "transparent",
                    cursor: "pointer",
                    fontFamily: font.body,
                    fontWeight: 700,
                    fontSize: 11,
                    letterSpacing: "0.45px",
                    textTransform: "uppercase",
                    color: color.ink60,
                    textAlign: "left",
                  }}
                >
                  <span>{group}</span>
                  <span aria-hidden="true" style={{ fontSize: 11, lineHeight: 1 }}>
                    {isCollapsed ? "▸" : "▾"}
                  </span>
                </button>
              )}
              {!isCollapsed && groupItems.map((item) => {
                const active = isActive(item.to);
                const Icon = item.icon;
                return (
                  <button
                    key={item.to}
                    type="button"
                    data-tour-anchor={item.tourAnchor}
                    onClick={() => go(item.to)}
                    title={iconOnly ? item.label : undefined}
                    aria-label={item.label}
                    aria-current={active ? "page" : undefined}
                    className="neo-sidebar-btn"
                    style={{
                      height: 32,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: iconOnly ? "center" : "space-between",
                      padding: iconOnly ? 0 : "0 10px",
                      border: `3px solid ${active ? color.ink : "transparent"}`,
                      background: active ? color.yellow : "transparent",
                      boxShadow: active ? `2px 2px 0px 0px ${color.ink}` : "none",
                      cursor: "pointer",
                      width: "100%",
                      textAlign: "left",
                      flexShrink: 0,
                      /* Nav active state snaps instantaneously per DESIGN.md §7
                         ("the yellow block does not animate"). */
                    }}
                  >
                    <span style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
                      <Icon sx={{ fontSize: 17, color: active ? color.onAccent : color.ink, flexShrink: 0 }} />
                      {!iconOnly && (
                        <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 12, color: active ? color.onAccent : color.ink, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                          {item.label}
                        </span>
                      )}
                    </span>
                    {!!item.badge && !iconOnly && (
                      <span
                        style={{
                          display: "inline-flex",
                          alignItems: "center",
                          padding: "1px 6px",
                          border: `2px solid ${color.ink}`,
                          background: color.blue,
                          fontFamily: font.body,
                          fontWeight: 700,
                          fontSize: 11,
                          color: color.onAccent,
                        }}
                      >
                        {item.badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          );
        });
      })()}
      </div>
    </nav>
  );

  if (!asDrawer) return rail;

  return (
    <>
      <div
        onClick={onClose}
        className="neo-scrim-enter"
        style={{ position: "fixed", inset: 0, background: scrim, zIndex: 1000 }}
      />
      {rail}
    </>
  );
}

export default function AppLayout() {
  const isMobile = useMediaQuery(MOBILE_BREAKPOINT);
  const isTablet = useMediaQuery(TABLET_BREAKPOINT);
  const [navOpen, setNavOpen] = useState(false);
  const location = useLocation();
  const [railPref, setRailPref] = useState<boolean>(() => {
    try {
      return localStorage.getItem(SIDEBAR_RAIL_KEY) === "true";
    } catch {
      return false;
    }
  });
  const [railOverride, setRailOverride] = useState<boolean | null>(null);
  const isFullBleed = /^\/(marketing\/)?automations\/[^/]+\/editor\/?$/.test(location.pathname);

  // Auto-collapse to 64px icon rail on wide results routes (/results)
  // unless the user explicitly toggled it during this visit.
  useEffect(() => {
    setRailOverride(null);
  }, [location.pathname]);

  const effectiveRailCollapsed =
    railOverride !== null ? railOverride : isWideTableRoute(location.pathname) ? true : railPref;

  const toggleRail = () => {
    const next = !effectiveRailCollapsed;
    setRailOverride(next);
    if (!isWideTableRoute(location.pathname)) {
      setRailPref(next);
      try {
        localStorage.setItem(SIDEBAR_RAIL_KEY, String(next));
      } catch {
        // Ignore storage errors
      }
    }
  };

  // A resize back to desktop (or a route change on mobile via `go` above)
  // must not leave the drawer's fixed-position markup mounted with stale
  // open state -- collapse it whenever the breakpoint itself changes.
  useEffect(() => {
    setNavOpen(false);
  }, [isMobile, isTablet]);

  return (
    <div style={{ display: "flex", flexDirection: "column", minHeight: "100vh", background: color.bg }}>
      <TopBar showMenuButton={isMobile || isTablet} isMobile={isMobile} onMenuClick={() => setNavOpen((v) => !v)} />
      <div style={{ display: "flex", flex: 1, minHeight: 0 }}>
        <Sidebar
          isMobile={isMobile}
          isTablet={isTablet}
          open={navOpen}
          railCollapsed={effectiveRailCollapsed}
          onToggleRail={toggleRail}
          onClose={() => setNavOpen(false)}
        />
        {/* key={pathname} forces a remount per route so neo-page-enter's
            mount animation replays on every navigation, not just first
            load. */}
        <div
          key={location.pathname}
          className="neo-page-enter"
          style={{
            flex: 1,
            minWidth: 0,
            padding: isFullBleed ? 0 : isTablet ? (isMobile ? 16 : 24) : 32,
          }}
        >
          <Outlet />
        </div>
      </div>
      <OnboardingFlow />
    </div>
  );
}
