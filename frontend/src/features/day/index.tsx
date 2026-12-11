/** Écran 2 — Journée (accueil) : résumé du jour, calcul du plan, plans du jour, alertes. */
import { ArrowRight, CircleAlert, Lock, RefreshCw, TriangleAlert } from "lucide-react";
import { useMemo } from "react";
import { Link, useNavigate } from "react-router-dom";

import { Notice, PageHeader } from "@/components/PageHeader";
import { ErrorState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { ViolationsPanel } from "@/components/ViolationsPanel";
import { fr } from "@/i18n/fr";
import { usePublishAlerts, type AppAlert } from "@/lib/alerts";
import { useCan, useCanSee } from "@/lib/auth/session";
import { isV2Alert, v2AlertLink, v2AlertRule } from "@/lib/stock/alerts";
import { formatDateLong, formatLocalTime } from "@/lib/format";
import type { Violation } from "@/lib/types";
import { useDay, withDay } from "@/lib/useDay";

import {
  useDashboard,
  useDayPlans,
  useDaySummary,
  useRecentEvents,
  type Dashboard,
  type DaySummary,
} from "./api";
import { ComputePanel, planLink } from "./ComputePanel";
import { PlansTable } from "./PlansTable";
import { ProjectionsPanel } from "./ProjectionsPanel";
import { ReplanPanel } from "./ReplanPanel";
import { EVENTS_PATH, RecentEvents } from "./RecentEvents";
import { SummaryCards } from "./SummaryCards";

const t = fr.screens.day;

const PENDING_DRAFT = "pending_draft";

/**
 * Version du plan restée en brouillon après un événement ou une modification (`pending_draft`) : première des
 * alertes, avec l'accès direct au brouillon à publier.
 */
function PendingDraftNotice({ dashboard, day }: { dashboard: Dashboard | undefined; day: string }) {
  const alert = dashboard?.alerts.find((candidate) => candidate.code === PENDING_DRAFT);
  const draft = dashboard?.pending_draft;
  const planId = draft?.plan_id ?? (alert?.payload?.plan_id as string | undefined);
  if (!alert && !draft) return null;
  const blocking = alert ? alert.severity === "blocking" : (draft?.blocking_count ?? 0) > 0;
  return (
    <Notice
      tone={blocking ? "blocking" : "warning"}
      icon={
        blocking ? (
          <CircleAlert className="size-3.5 shrink-0" />
        ) : (
          <TriangleAlert className="size-3.5 shrink-0" />
        )
      }
      action={
        planId && (
          <Button asChild size="sm" variant="outline">
            <Link to={planLink(planId, day)}>
              {t.alerts.openDraft}
              <ArrowRight />
            </Link>
          </Button>
        )
      }
      className="items-start"
    >
      <strong className="font-semibold">
        {draft ? t.alerts.pendingDraft(draft.version) : t.alerts.pendingDraftTitle}
      </strong>
      {alert ? ` — ${alert.message}` : ""}
    </Notice>
  );
}

/** Alerte du jour : une violation au format commun, plus l'écran où la traiter. */
type DayAlert = Violation & { to: string };

/** Alertes du jour sous la forme commune des violations : celles du tableau de bord, puis celles de la préparation. */
function buildAlerts(
  dashboard: Dashboard | undefined,
  summary: DaySummary | undefined,
  day: string,
): DayAlert[] {
  // La version restée en brouillon a son propre bandeau, en tête (voir `PendingDraftNotice`).
  const listed = (dashboard?.alerts ?? []).filter((alert) => alert.code !== PENDING_DRAFT);
  const alerts: DayAlert[] = listed.map((alert) => {
    // Alertes de stock de l'addendum V2 : règle RS-xx, et lien vers la page Stocks où les traiter.
    if (isV2Alert(alert)) {
      return {
        rule_code: v2AlertRule(alert.code),
        severity: alert.severity,
        message: `${t.v2.alertTitles[alert.code]} — ${alert.message}`,
        trip_id: alert.trip_id,
        to: v2AlertLink(alert, day),
      };
    }
    const context = [
      alert.trip_seq != null ? t.alerts.trip(alert.trip_seq) : null,
      alert.occurred_at ? formatLocalTime(alert.occurred_at) : null,
    ].filter(Boolean);
    const fromEvent = alert.source === "event" || alert.event_id != null;
    return {
      // Une alerte d'événement n'a pas de code RM-xx : son message est le résumé rédigé par le serveur.
      rule_code: fromEvent ? t.alerts.sources.event : alert.code,
      severity: alert.severity,
      message: context.length > 0 ? `${context.join(" · ")} — ${alert.message}` : alert.message,
      trip_id: alert.trip_id,
      to: withDay(fromEvent ? EVENTS_PATH : "/plan", day),
    };
  });
  if (summary && summary.depot_stocks.missing > 0) {
    alerts.push({
      rule_code: "RM-08",
      severity: "warning",
      message: t.alerts.missingStocks(summary.depot_stocks.missing),
      to: withDay("/disponibilite?tab=stocks", day),
    });
  }
  if (summary && summary.drivers.blocked_rm03 > 0) {
    alerts.push({
      rule_code: "RM-03",
      severity: "warning",
      message: t.alerts.driversRm03(summary.drivers.blocked_rm03),
      to: withDay("/disponibilite?tab=drivers", day),
    });
  }
  return alerts;
}

export default function DayPage() {
  const { day, today } = useDay();
  const canCompute = useCan("plan.write");
  const canWriteOrders = useCan("orders.write");
  const canWriteStocks = useCan("availability.stocks.write");

  const summary = useDaySummary(day);
  const plans = useDayPlans(day);
  const dashboard = useDashboard(day);
  const canSeeEvents = useCanSee("events");
  const events = useRecentEvents(day, canSeeEvents);
  const navigate = useNavigate();

  const planList = plans.data?.items ?? [];
  const lastPlan =
    planList.find((plan) => plan.kind === "computed" && plan.computed_at) ??
    planList.find((plan) => plan.computed_at);

  const alerts = useMemo(
    () => buildAlerts(dashboard.data, summary.data, day),
    [dashboard.data, summary.data, day],
  );

  // Zone d'alertes de la coquille : ce qui reste à traiter avant de planifier ou de publier.
  const shellAlerts = useMemo<AppAlert[]>(() => {
    const list: AppAlert[] = [];
    const blocking = dashboard.data?.summary.alerts_blocking ?? 0;
    if (blocking > 0) {
      list.push({
        id: "plan-blocking",
        severity: "blocking",
        title: t.alerts.shellBlocking(blocking),
        to: withDay("/plan", day),
      });
    }
    const missing = summary.data?.depot_stocks.missing ?? 0;
    if (missing > 0) {
      list.push({
        id: "stocks-missing",
        severity: "warning",
        title: t.alerts.shellMissingStocks(missing),
        to: withDay("/disponibilite?tab=stocks", day),
      });
    }
    return list;
  }, [dashboard.data, summary.data, day]);
  usePublishAlerts("day", shellAlerts);

  const refreshing = summary.isFetching || plans.isFetching || dashboard.isFetching || events.isFetching;
  const refresh = () => {
    void summary.refetch();
    void plans.refetch();
    void dashboard.refetch();
    if (canSeeEvents) void events.refetch();
  };

  return (
    <div className="flex min-h-full flex-col gap-3 p-4" data-testid="screen-day">
      <PageHeader
        title={fr.nav.screens.day}
        subtitle={t.subtitle(formatDateLong(day))}
        actions={
          <Button variant="outline" size="sm" onClick={refresh} disabled={refreshing}>
            <RefreshCw className={refreshing ? "animate-spin" : undefined} />
            {t.refresh}
          </Button>
        }
      />
      {!canCompute && (
        <Notice tone="neutral" icon={<Lock className="size-3.5" />}>
          {t.readOnly}
        </Notice>
      )}

      <SummaryCards
        day={day}
        summary={summary.data}
        loading={summary.isLoading}
        error={summary.error}
        onRetry={() => void summary.refetch()}
        canWriteOrders={canWriteOrders}
        canWriteStocks={canWriteStocks}
      />

      {/* RJ-05 : une date future montre ce qui pèse déjà sur la journée. */}
      {day > today && <ProjectionsPanel day={day} />}
      <ReplanPanel day={day} canWrite={canWriteOrders} pastDay={day < today} />

      <div className="grid gap-3 xl:grid-cols-[minmax(0,5fr)_minmax(0,4fr)]">
        <ComputePanel
          day={day}
          canCompute={canCompute}
          confirmedCount={summary.data?.orders.by_status.confirmed}
          lastPlan={lastPlan}
        />
        {dashboard.error && !dashboard.data ? (
          <div className="rounded-md border bg-card">
            <ErrorState
              compact
              title={t.alerts.title}
              error={dashboard.error}
              onRetry={() => void dashboard.refetch()}
            />
          </div>
        ) : (
          <div className="flex min-w-0 flex-col gap-3" data-testid="day-alerts">
            <PendingDraftNotice dashboard={dashboard.data} day={day} />
            <ViolationsPanel
              violations={alerts}
              title={t.alerts.title}
              onSelect={alerts.length > 0 ? (alert) => navigate((alert as DayAlert).to) : undefined}
            />
            {canSeeEvents && (
              <RecentEvents
                day={day}
                events={events.data?.items ?? []}
                total={events.data?.total ?? 0}
                loading={events.isLoading}
                error={events.error}
                onRetry={() => void events.refetch()}
              />
            )}
          </div>
        )}
      </div>

      <section aria-label={t.plans.title} className="flex flex-col gap-1.5">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-foreground/70">{t.plans.title}</h2>
        <PlansTable
          day={day}
          plans={planList}
          loading={plans.isLoading}
          fetching={plans.isFetching}
          error={plans.error}
          onRetry={() => void plans.refetch()}
        />
      </section>
    </div>
  );
}
