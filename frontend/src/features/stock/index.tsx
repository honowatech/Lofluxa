/**
 * Page « Stocks » (addendum V2) : trois stocks par dépôt et produit à un instant choisi (déplaçable, en transit,
 * réel ; projection RS-07 pour un instant futur), inventaires (RS-01, RS-02), réceptions (RS-03), historique des
 * mouvements avec annulation motivée (RS-05), produit à bord par camion et son issue (RS-10 à RS-12).
 */
import { ChevronLeft, ChevronRight, ClipboardCheck, Clock, Info, Lock } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { DateInput, normalizeTime, TimeInput } from "@/components/forms";
import { Notice, PageHeader } from "@/components/PageHeader";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { fr } from "@/i18n/fr";
import { useCan } from "@/lib/auth/session";
import { isValidHm } from "@/lib/stock/time";
import { STOCK_MOVEMENT_KINDS, type StockMovementKind } from "@/lib/types";

import { CountDialog, type CountTarget } from "./CountDialog";
import { useInstant } from "./instant";
import { MovementsTab } from "./MovementsTab";
import { OnBoardTab } from "./OnBoardTab";
import { ReceiptsTab } from "./ReceiptsTab";
import { StocksTable } from "./StocksTable";

const t = fr.screens.stock;
const TABS = ["stocks", "receipts", "movements", "on-board"] as const;
type TabId = (typeof TABS)[number];
const TAB_LABEL: Record<TabId, string> = {
  stocks: t.tabs.stocks,
  receipts: t.tabs.receipts,
  movements: t.tabs.movements,
  "on-board": t.tabs.onBoard,
};

function InstantPicker({ instant }: { instant: ReturnType<typeof useInstant> }) {
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? instant.time ?? instant.effectiveTime ?? "";
  const commit = (text: string) => {
    const hm = normalizeTime(text);
    setDraft(null);
    if (hm === "") instant.setTime(null);
    else if (isValidHm(hm)) instant.setTime(hm);
  };
  const invalid = draft !== null && draft !== "" && !isValidHm(normalizeTime(draft));
  return (
    <div className="flex flex-wrap items-end gap-1.5" role="group" aria-label={t.instant.label}>
      <Button
        variant="outline"
        size="icon-sm"
        onClick={instant.previous}
        aria-label={t.instant.previousDay}
        title={t.instant.previousDay}
      >
        <ChevronLeft />
      </Button>
      <div className="flex flex-col gap-0.5">
        <Label htmlFor="stock-instant-day" className="text-2xs uppercase tracking-wide text-muted-foreground">
          {t.instant.label}
        </Label>
        <DateInput
          id="stock-instant-day"
          aria-label={t.instant.day}
          required
          value={instant.day}
          onChange={(next) => next && instant.setDay(next)}
          className="h-7 w-[7.25rem] px-1.5"
        />
      </div>
      <TimeInput
        aria-label={t.instant.time}
        value={shown}
        placeholder={fr.fields.timePlaceholder}
        onChange={setDraft}
        onBlur={(event) => commit(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") commit((event.target as HTMLInputElement).value);
        }}
        aria-invalid={invalid}
        className="h-7"
      />
      <Button
        variant="outline"
        size="icon-sm"
        onClick={instant.next}
        aria-label={t.instant.nextDay}
        title={t.instant.nextDay}
      >
        <ChevronRight />
      </Button>
      <Button
        variant={instant.isToday && !instant.time ? "ghost" : "secondary"}
        size="sm"
        onClick={instant.goNow}
      >
        <Clock />
        {t.instant.now}
      </Button>
      {invalid && (
        <span role="alert" className="text-xs text-destructive">
          {t.instant.invalid}
        </span>
      )}
    </div>
  );
}

export default function StockPage() {
  const instant = useInstant();
  const canWrite = useCan("availability.stocks.write");
  const canCancel = useCan("stock.movements.cancel");
  const canSettle = useCan("stock.onboard.write");
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab");
  const tab: TabId = TABS.some((id) => id === requested) ? (requested as TabId) : "stocks";
  const kindParam = params.get("kind");
  const initialKind = STOCK_MOVEMENT_KINDS.find((kind) => kind === kindParam) ?? null;
  const settleTruckId = params.get("settle");
  const [countTarget, setCountTarget] = useState<CountTarget | null>(null);

  const setParam = (name: string, value: string | null) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value) next.set(name, value);
        else next.delete(name);
        return next;
      },
      { replace: true },
    );

  return (
    <div className="flex h-full flex-col gap-3 p-4" data-testid="screen-stock">
      <PageHeader
        title={fr.nav.screens.stock}
        subtitle={t.subtitle}
        actions={
          canWrite && (
            <Button size="sm" onClick={() => setCountTarget({})}>
              <ClipboardCheck />
              {t.table.newCount}
            </Button>
          )
        }
      />
      <Notice tone="info" icon={<Info className="size-3.5 shrink-0" />}>
        {t.explanation}
      </Notice>
      {!canWrite && (
        <Notice tone="neutral" icon={<Lock className="size-3.5" />}>
          {t.readOnly}
        </Notice>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <InstantPicker instant={instant} />
        <p className="text-xs text-muted-foreground" data-testid="instant-label" aria-live="polite">
          {instant.future ? t.instant.projection(instant.label) : t.instant.past(instant.label)}
        </p>
      </div>

      <Tabs
        value={tab}
        onValueChange={(value) => setParam("tab", value)}
        className="flex min-h-0 flex-1 flex-col"
      >
        <TabsList>
          {TABS.map((id) => (
            <TabsTrigger key={id} value={id}>
              {TAB_LABEL[id]}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="stocks" className="min-h-0 flex-1 overflow-auto pt-3">
          <StocksTable at={instant.at} future={instant.future} canCount={canWrite} onCount={setCountTarget} />
        </TabsContent>
        <TabsContent value="receipts" className="min-h-0 flex-1 overflow-auto pt-3">
          <ReceiptsTab day={instant.day} canWrite={canWrite} canCancel={canCancel} />
        </TabsContent>
        <TabsContent value="movements" className="min-h-0 flex-1 overflow-auto pt-3">
          <MovementsTab
            key={`${instant.day}:${initialKind ?? ""}`}
            day={instant.day}
            initialKind={initialKind as StockMovementKind | null}
            canCancel={canCancel}
          />
        </TabsContent>
        <TabsContent value="on-board" className="min-h-0 flex-1 overflow-auto pt-3">
          <OnBoardTab
            day={instant.day}
            at={instant.at}
            canSettle={canSettle}
            initialUnsettled={params.get("unsettled") === "1"}
            settleTruckId={settleTruckId}
            onSettleHandled={() => setParam("settle", null)}
          />
        </TabsContent>
      </Tabs>

      <CountDialog target={countTarget} onClose={() => setCountTarget(null)} />
    </div>
  );
}
