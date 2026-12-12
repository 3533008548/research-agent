import type { ReactNode } from "react";
import type { AppPage } from "../lib/workspace";
import { BrandMark, Icon } from "./Icon";

export type NavigationProps = {
  page: AppPage;
  onNavigate: (page: AppPage) => void;
  onDaily: () => void;
  onHistory: () => void;
  paperCount: number;
};

export function AppNavigation({ page, onNavigate, onDaily, onHistory, paperCount, create, children }:
  NavigationProps & { create?: ReactNode; children?: ReactNode }) {
  const expanded = Boolean(create);
  return (
    <nav className={`app-navigation ${expanded ? "navigation-expanded" : "navigation-rail"}`} aria-label="应用导航">
      {!expanded && <BrandMark />}
      <button type="button" className="app-navigation-button app-navigation-workspace"
        aria-label="工作台" title="工作台" aria-current={page === "workspace" ? "page" : undefined}
        aria-controls="app-page-workspace" onClick={() => onNavigate("workspace")}>
        {expanded ? <><BrandMark /><strong>Research Agent</strong></> : <Icon name="home" />}
      </button>
      {create}
      <button type="button" className="app-navigation-button app-navigation-library"
        aria-label="论文库" title="论文库" aria-current={page === "library" ? "page" : undefined}
        aria-controls="app-page-library" onClick={() => onNavigate("library")}>
        <Icon name="book" />{expanded && <>论文库<small>{paperCount}</small></>}
      </button>
      {page === "workspace" && <>
        <button type="button" className="app-navigation-button" aria-label="每日检索" title="每日检索" onClick={onDaily}>
          <Icon name="calendar" />{expanded && "每日检索"}
        </button>
        <button type="button" className="app-navigation-button" aria-label="历史运行" title="历史运行" onClick={onHistory}>
          <Icon name="clock" />{expanded && "历史运行"}
        </button>
      </>}
      {children}
      <button type="button" className="app-navigation-button app-navigation-settings"
        aria-label="设置" title="设置" aria-current={page === "settings" ? "page" : undefined}
        aria-controls="app-page-settings" onClick={() => onNavigate("settings")}>
        <Icon name="settings" />{expanded && "设置"}
      </button>
    </nav>
  );
}
