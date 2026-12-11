/**
 * Assistant de panne à quatre options (F6.1 V2, RP-01 à RP-05) : tournée et heure → lieu (saisi ou estimé) →
 * les quatre options en cartes comparables (conséquences, candidats, violations) → paramètres de l'option et
 * confirmation (`POST /events/truck-breakdown` avec `option`).
 */
import { CheckCircle2, MapPin } from "lucide-react";
import { useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { NumberInput } from "@/components/forms";
import { notify } from "@/components/notify";
import { Notice } from "@/components/PageHeader";
import { EmptyState, ErrorState, LoadingState, Spinner } from "@/components/states";
import { StatusBadge } from "@/components/StatusBadge";
import { Steps } from "@/components/Steps";
import { CompartmentMap, isMapComplete, type MapSource } from "@/components/stock/CompartmentMap";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ViolationsPanel } from "@/components/ViolationsPanel";
import { fr } from "@/i18n/fr";
import { EMPTY, formatLiters, formatLocalTime, formatNumber } from "@/lib/format";
import { useTruckRefs } from "@/lib/stock/api";
import { BREAKDOWN_OPTIONS, type BreakdownOption, type BreakdownOptionOut, type IsoDate } from "@/lib/types";
import { withDay } from "@/lib/useDay";
import { cn } from "@/lib/utils";

import { ApiErrorNotice } from "./ApiErrorNotice";
import { usePublishedTrips, type EventResultOut, type PublishedTrip } from "./api";
import { useBreakdownOptions, useDeclareBreakdown } from "./breakdownApi";
import { EventTimeField, parseEventTime } from "./EventTime";
import { PlanResult } from "./PlanResult";

const t = fr.screens.events.breakdown;
const STEPS = ["trip", "location", "options", "confirm"] as const;
const DEFAULT_REPAIR_MIN = 120;

function Radio({
  name,
  value,
  checked,
  onChange,
  disabled,
  children,
  className,
}: {
  name: string;
  value: string;
  checked: boolean;
  onChange: () => void;
  disabled?: boolean;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label
      className={cn(
        "flex cursor-pointer items-start gap-2.5 rounded-md border px-3 py-2 transition-colors",
        checked ? "border-primary bg-accent/60" : "hover:bg-muted/60",
        disabled && "cursor-not-allowed opacity-60 hover:bg-transparent",
        className,
      )}
    >
      <input
        type="radio"
        name={name}
        value={value}
        checked={checked}
        onChange={onChange}
        disabled={disabled}
        className="mt-1 size-3.5 accent-[hsl(var(--primary))]"
      />
      <span className="min-w-0 flex-1">{children}</span>
    </label>
  );
}

/** Une option en carte : mêmes rubriques dans le même ordre pour les quatre, pour les comparer d'un coup d'œil. */
function OptionCard({
  name,
  option,
  checked,
  onChange,
}: {
  name: string;
  option: BreakdownOptionOut;
  checked: boolean;
  onChange: () => void;
}) {
  const head = t.options[option.option];
  const eligible = option.replacement_truck_candidates.filter((candidate) => candidate.eligible).length;
  const blocking = option.violations.filter((violation) => violation.severity === "blocking").length;
  return (
    <Radio
      name={name}
      value={option.option}
      checked={checked}
      onChange={onChange}
      disabled={!option.available}
      className="h-full"
    >
      <span className="flex flex-col gap-1.5" data-testid={`option-${option.option}`}>
        <span className="flex flex-wrap items-center gap-1.5">
          <span className="num text-xs font-semibold text-muted-foreground">{head.code}</span>
          <span className="text-sm font-semibold">{head.title}</span>
          <Badge tone={option.available ? "success" : "muted"} className="ml-auto">
            {option.available ? t.available : t.unavailable}
          </Badge>
        </span>
        {!option.available && option.reason_unavailable && (
          <span className="text-xs font-medium text-warning">{option.reason_unavailable}</span>
        )}
        <span className="text-xs">{option.summary}</span>
        <span className="flex flex-wrap gap-1">
          <Badge tone="neutral">{t.stops(option.affected_stops.length)}</Badge>
          <Badge tone="neutral">{t.candidates(eligible, option.replacement_truck_candidates.length)}</Badge>
          <Badge tone={blocking > 0 ? "blocking" : option.violations.length > 0 ? "warning" : "success"}>
            {t.violations(option.violations.length)}
          </Badge>
        </span>
        {option.affected_stops.length > 0 && (
          <ul className="flex flex-col gap-0.5 border-t pt-1">
            {option.affected_stops.map((stop) => (
              <li key={stop.stop_id} className="flex items-center gap-1.5 text-xs">
                <span className="num w-4 text-right text-muted-foreground">{stop.seq}</span>
                <span className="min-w-0 flex-1 truncate">{stop.station_code ?? EMPTY}</span>
                <span className="num text-muted-foreground">
                  {formatLocalTime(stop.planned_arrival_at)}
                  {stop.simulated_arrival_at ? ` → ${formatLocalTime(stop.simulated_arrival_at)}` : ""}
                </span>
              </li>
            ))}
          </ul>
        )}
        <span className="border-t pt-1 text-xs">
          <span className="font-medium">{t.onBoard} : </span>
          {option.on_board.length === 0
            ? t.onBoardNone
            : option.on_board
                .map(
                  (line) =>
                    `C${line.compartment_position ?? "?"} ${line.product_code ?? EMPTY} ${formatLiters(line.volume_l)}${line.fate ? ` (${line.fate})` : ""}`,
                )
                .join(" · ")}
        </span>
        {option.violations.length > 0 && (
          <ViolationsPanel violations={option.violations} title={t.violationsTitle} maxListHeight={120} />
        )}
      </span>
    </Radio>
  );
}

export function BreakdownWizard({
  day,
  open,
  onOpenChange,
}: {
  day: IsoDate;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const ids = useId();
  const [step, setStep] = useState(0);
  const [tripId, setTripId] = useState<string | null>(null);
  const [time, setTime] = useState("");
  const [reason, setReason] = useState("");
  const [locationMode, setLocationMode] = useState<"estimated" | "entered">("estimated");
  const [lat, setLat] = useState<number | null>(null);
  const [lon, setLon] = useState<number | null>(null);
  const [repairDelay, setRepairDelay] = useState<number | null>(DEFAULT_REPAIR_MIN);
  const [option, setOption] = useState<BreakdownOption | null>(null);
  const [truckId, setTruckId] = useState<string | null>(null);
  const [map, setMap] = useState<Record<string, string>>({});
  const [lossReason, setLossReason] = useState("");
  const [tried, setTried] = useState(false);
  const [done, setDone] = useState<{
    result: EventResultOut;
    option: BreakdownOption;
    trip: PublishedTrip;
  } | null>(null);
  const { valid: timeValid, occurredAt } = parseEventTime(day, time);

  const trips = usePublishedTrips(day, open);
  const declare = useDeclareBreakdown();
  const trucks = useTruckRefs(open && option === "transfer_on_site");

  useEffect(() => {
    if (!open) return;
    setStep(0);
    setTripId(null);
    setTime("");
    setReason("");
    setLocationMode("estimated");
    setLat(null);
    setLon(null);
    setRepairDelay(DEFAULT_REPAIR_MIN);
    setOption(null);
    setTruckId(null);
    setMap({});
    setLossReason("");
    setTried(false);
    setDone(null);
    declare.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const tripList = (trips.data ?? []).filter((item) =>
    item.trip.stops.some((stop) => stop.status === "pending"),
  );
  const selected = tripList.find((item) => item.trip.id === tripId) ?? null;
  const coordsValid =
    locationMode === "estimated" ||
    (lat !== null && lon !== null && Math.abs(lat) <= 90 && Math.abs(lon) <= 180);
  const location =
    locationMode === "entered" && coordsValid && lat !== null && lon !== null ? { lat, lon } : null;
  const options = useBreakdownOptions(
    { tripId, occurredAt, location, repairDelayMin: repairDelay },
    open && step >= 2 && !done,
  );
  const ordered = useMemo(() => {
    const list = options.data?.options ?? [];
    return BREAKDOWN_OPTIONS.map((value) => list.find((item) => item.option === value)).filter(
      (item): item is BreakdownOptionOut => !!item,
    );
  }, [options.data]);
  const chosen = ordered.find((item) => item.option === option) ?? null;

  // Option devenue indisponible (autre lieu, autre heure) : abandonnée.
  useEffect(() => {
    if (option && options.data && !chosen?.available) setOption(null);
  }, [option, options.data, chosen]);

  const sources: MapSource[] = (chosen?.on_board ?? []).map((line) => ({
    compartment_id: line.compartment_id,
    compartment_position: line.compartment_position ?? 0,
    product_code: line.product_code ?? "",
    volume_l: line.volume_l,
  }));
  const transferTruck = trucks.data?.find((truck) => truck.id === truckId) ?? null;

  const problem =
    step === 3
      ? !chosen?.available
        ? t.required.option
        : (option === "reload_at_depot" || option === "transfer_on_site") && !truckId
          ? t.required.truck
          : option === "transfer_on_site" && !isMapComplete(sources, map)
            ? t.required.map
            : option === "repair_on_site" && (repairDelay === null || repairDelay <= 0)
              ? t.required.delay
              : option === "loss" && !lossReason.trim()
                ? t.required.reason
                : null
      : null;

  const canContinue =
    (step === 0 && !!selected && timeValid) ||
    (step === 1 && coordsValid) ||
    (step === 2 && !!chosen?.available && !options.isFetching);

  const chooseOption = (value: BreakdownOption) => {
    setOption(value);
    setTruckId(null);
    setMap({});
  };

  const confirm = async () => {
    setTried(true);
    if (!selected || !option || problem) return;
    try {
      const result = await declare.mutateAsync({
        trip_id: selected.trip.id,
        option,
        ...(occurredAt ? { occurred_at: occurredAt } : {}),
        ...(reason.trim() ? { reason: reason.trim() } : {}),
        ...(location ? { location } : {}),
        ...(option === "reload_at_depot" ? { replacement_truck_id: truckId as string } : {}),
        ...(option === "transfer_on_site"
          ? {
              transfer_truck_id: truckId as string,
              compartment_map: Object.fromEntries(
                sources.map((s) => [s.compartment_id, map[s.compartment_id]]),
              ),
            }
          : {}),
        ...(option === "repair_on_site" ? { repair_delay_min: repairDelay as number } : {}),
        ...(option === "loss" ? { loss_reason: lossReason.trim() } : {}),
      });
      setDone({ result, option, trip: selected });
      notify.success(t.done.toast);
    } catch {
      // Erreur affichée dans la boîte.
    }
  };

  const stepName = STEPS[step];
  // Lieu saisi (`gps`) : coordonnées ; estimé entre deux arrêts ou au dépôt : repère lisible du serveur.
  const locationText = options.data?.location
    ? options.data.location.source !== "gps" && options.data.location.label
      ? t.location.usedEstimated(options.data.location.label)
      : t.location.used(
          formatNumber(options.data.location.lat, 4),
          formatNumber(options.data.location.lon, 4),
        )
    : null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-5xl"
        aria-describedby={`${ids}-description`}
        data-testid="breakdown-wizard"
      >
        <DialogHeader>
          <DialogTitle>{t.title}</DialogTitle>
          <DialogDescription id={`${ids}-description`}>{t.description}</DialogDescription>
        </DialogHeader>

        {done ? (
          <>
            <DialogBody className="flex flex-col gap-3">
              <p className="flex items-center gap-1.5 text-sm font-medium">
                <CheckCircle2 className="size-4 text-success" aria-hidden />
                {t.done.title} — {t.options[done.option].code} {t.options[done.option].title}
              </p>
              <p className="text-sm">{done.result.event.summary}</p>
              <PlanResult result={done.result} day={day} onNavigate={() => onOpenChange(false)} />
              {done.option === "reload_at_depot" && (
                <Notice
                  tone="warning"
                  action={
                    <Button asChild size="sm" variant="outline" className="text-foreground">
                      <Link
                        to={withDay(`/stocks?tab=on-board&settle=${done.trip.trip.truck_id}`, day)}
                        onClick={() => onOpenChange(false)}
                      >
                        {t.done.settle}
                      </Link>
                    </Button>
                  }
                >
                  {t.done.onBoardStays}
                </Notice>
              )}
              {done.option !== "repair_on_site" && (
                <Notice tone="neutral">{t.done.unavailableUntilRepaired}</Notice>
              )}
            </DialogBody>
            <DialogFooter>
              <Button onClick={() => onOpenChange(false)}>{fr.common.close}</Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <div className="border-b px-5 py-2">
              <Steps
                label={t.stepOf(step + 1, STEPS.length)}
                steps={STEPS.map((name) => ({ id: name, label: t.steps[name] }))}
                current={stepName}
              />
            </div>
            <DialogBody className="flex min-h-[18rem] flex-col gap-3">
              {stepName === "trip" &&
                (trips.isLoading ? (
                  <LoadingState compact label={t.loadingPlans} />
                ) : trips.error ? (
                  <ErrorState compact error={trips.error} onRetry={() => trips.refetch()} />
                ) : tripList.length === 0 ? (
                  <EmptyState compact description={t.tripsNone} />
                ) : (
                  <>
                    <fieldset className="grid grid-cols-2 gap-1.5">
                      <legend className="mb-1.5 text-sm font-medium">{t.tripLabel}</legend>
                      {tripList.map((item) => (
                        <Radio
                          key={item.trip.id}
                          name={`${ids}-trip`}
                          value={item.trip.id}
                          checked={tripId === item.trip.id}
                          onChange={() => {
                            setTripId(item.trip.id);
                            setOption(null);
                          }}
                        >
                          <span className="flex flex-wrap items-center gap-x-2 text-sm">
                            <span className="font-medium">
                              {fr.screens.events.assistant.trips.option(
                                item.trip.seq,
                                item.trip.truck_plate ?? null,
                                item.trip.driver_name ?? null,
                              )}
                            </span>
                            <StatusBadge kind="trip" value={item.trip.status} />
                          </span>
                        </Radio>
                      ))}
                    </fieldset>
                    <div className="grid grid-cols-2 gap-3">
                      <EventTimeField
                        label={t.time}
                        hint={t.timeHint}
                        value={time}
                        onChange={setTime}
                        invalid={!timeValid}
                      />
                      <div className="flex flex-col gap-1">
                        <Label htmlFor={`${ids}-reason`}>
                          {t.reason}
                          <span className="ml-1 font-normal text-muted-foreground">
                            ({fr.common.optional})
                          </span>
                        </Label>
                        <Input
                          id={`${ids}-reason`}
                          value={reason}
                          maxLength={500}
                          placeholder={t.reasonPlaceholder}
                          onChange={(event) => setReason(event.target.value)}
                        />
                      </div>
                    </div>
                  </>
                ))}

              {stepName === "location" && (
                <fieldset className="flex flex-col gap-2">
                  <legend className="mb-1.5 flex items-center gap-1.5 text-sm font-medium">
                    <MapPin className="size-4" aria-hidden />
                    {t.location.label}
                  </legend>
                  <Radio
                    name={`${ids}-location`}
                    value="estimated"
                    checked={locationMode === "estimated"}
                    onChange={() => setLocationMode("estimated")}
                  >
                    <span className="block text-sm font-medium">{t.location.estimated}</span>
                    <span className="block text-xs text-muted-foreground">{t.location.estimatedHint}</span>
                  </Radio>
                  <Radio
                    name={`${ids}-location`}
                    value="entered"
                    checked={locationMode === "entered"}
                    onChange={() => setLocationMode("entered")}
                  >
                    <span className="block text-sm font-medium">{t.location.entered}</span>
                    <span className="block text-xs text-muted-foreground">{t.location.enteredHint}</span>
                  </Radio>
                  {locationMode === "entered" && (
                    <div className="ml-6 flex items-end gap-3">
                      <div className="flex flex-col gap-1">
                        <Label htmlFor={`${ids}-lat`}>{t.location.lat}</Label>
                        <NumberInput id={`${ids}-lat`} value={lat} onChange={setLat} className="w-32" />
                      </div>
                      <div className="flex flex-col gap-1">
                        <Label htmlFor={`${ids}-lon`}>{t.location.lon}</Label>
                        <NumberInput id={`${ids}-lon`} value={lon} onChange={setLon} className="w-32" />
                      </div>
                    </div>
                  )}
                  {!coordsValid && lat !== null && lon !== null && (
                    <p role="alert" className="text-xs text-destructive">
                      {t.location.invalid}
                    </p>
                  )}
                </fieldset>
              )}

              {stepName === "options" && (
                <>
                  <div className="flex flex-wrap items-end gap-3">
                    <div className="flex flex-col gap-1">
                      <Label htmlFor={`${ids}-delay`}>{t.repairDelay}</Label>
                      <NumberInput
                        id={`${ids}-delay`}
                        value={repairDelay}
                        onChange={setRepairDelay}
                        unit={t.minutes}
                        className="w-28"
                      />
                    </div>
                    <p className="pb-1 text-xs text-muted-foreground">{t.repairDelayHint}</p>
                    {locationText && (
                      <p
                        className="ml-auto pb-1 text-xs text-muted-foreground"
                        data-testid="breakdown-location"
                      >
                        {locationText}
                      </p>
                    )}
                  </div>
                  {options.isLoading ? (
                    <LoadingState compact label={t.loadingOptions} />
                  ) : options.error ? (
                    <ErrorState compact error={options.error} onRetry={() => options.refetch()} />
                  ) : (
                    <fieldset className="grid grid-cols-2 gap-2" data-testid="breakdown-options">
                      <legend className="mb-1.5 text-sm font-medium">{t.optionsLegend}</legend>
                      {ordered.map((item) => (
                        <OptionCard
                          key={item.option}
                          name={`${ids}-option`}
                          option={item}
                          checked={option === item.option}
                          onChange={() => chooseOption(item.option)}
                        />
                      ))}
                    </fieldset>
                  )}
                </>
              )}

              {stepName === "confirm" && selected && chosen && (
                <>
                  <section aria-label={t.recap.title}>
                    <h3 className="mb-1.5 text-sm font-medium">{t.recap.title}</h3>
                    <dl className="grid grid-cols-[11rem_minmax(0,1fr)] items-baseline gap-x-3 gap-y-1 rounded-md border px-3 py-2 text-sm">
                      <dt className="text-xs text-muted-foreground">{t.recap.trip}</dt>
                      <dd>
                        {fr.screens.events.assistant.trips.option(
                          selected.trip.seq,
                          selected.trip.truck_plate ?? null,
                          selected.trip.driver_name ?? null,
                        )}
                      </dd>
                      <dt className="text-xs text-muted-foreground">{t.recap.option}</dt>
                      <dd className="font-medium">
                        {t.options[chosen.option].code} — {t.options[chosen.option].title}
                      </dd>
                      <dt className="text-xs text-muted-foreground">{t.recap.time}</dt>
                      <dd className="num">{occurredAt ? formatLocalTime(occurredAt) : t.recap.now}</dd>
                      <dt className="text-xs text-muted-foreground">{t.recap.location}</dt>
                      <dd className="text-xs">{locationText ?? EMPTY}</dd>
                    </dl>
                    <p className="mt-1.5 text-xs text-muted-foreground">{chosen.summary}</p>
                  </section>

                  {(option === "reload_at_depot" || option === "transfer_on_site") && (
                    <fieldset className="flex flex-col gap-1.5">
                      <legend className="mb-1 text-sm font-medium">
                        {option === "reload_at_depot" ? t.chooseTruck : t.chooseTransferTruck}
                      </legend>
                      {chosen.replacement_truck_candidates.map((candidate) => (
                        <Radio
                          key={candidate.truck_id}
                          name={`${ids}-truck`}
                          value={candidate.truck_id}
                          checked={truckId === candidate.truck_id}
                          onChange={() => {
                            setTruckId(candidate.truck_id);
                            setMap({});
                          }}
                          disabled={!candidate.eligible}
                        >
                          <span className="flex flex-wrap items-center gap-2 text-sm">
                            <span className="font-medium">
                              {t.candidateLine(
                                candidate.plate,
                                candidate.suggested_driver_name ?? candidate.assigned_driver_name ?? null,
                                option === "transfer_on_site"
                                  ? Object.keys(candidate.compartment_map).length
                                  : null,
                              )}
                            </span>
                            {!candidate.eligible && <Badge tone="warning">{t.ineligible}</Badge>}
                          </span>
                          {candidate.reasons.map((item, index) => (
                            <span key={index} className="block text-xs text-warning">
                              {item.rule_code && (
                                <span className="num font-semibold">{item.rule_code} — </span>
                              )}
                              {item.message}
                            </span>
                          ))}
                        </Radio>
                      ))}
                    </fieldset>
                  )}

                  {option === "transfer_on_site" && transferTruck && sources.length > 0 && (
                    <CompartmentMap
                      sources={sources}
                      targets={transferTruck.compartments}
                      value={map}
                      onChange={setMap}
                    />
                  )}

                  {option === "repair_on_site" && (
                    <div className="flex flex-col gap-1">
                      <Label htmlFor={`${ids}-delay-confirm`}>{t.repairDelay}</Label>
                      <NumberInput
                        id={`${ids}-delay-confirm`}
                        value={repairDelay}
                        onChange={setRepairDelay}
                        unit={t.minutes}
                        className="w-28"
                      />
                    </div>
                  )}

                  {option === "loss" && (
                    <div className="flex flex-col gap-1">
                      <Label htmlFor={`${ids}-loss`}>{t.lossReason}</Label>
                      <Input
                        id={`${ids}-loss`}
                        value={lossReason}
                        maxLength={500}
                        aria-required
                        placeholder={t.lossReasonPlaceholder}
                        onChange={(event) => setLossReason(event.target.value)}
                      />
                    </div>
                  )}

                  {chosen.violations.length > 0 && (
                    <ViolationsPanel violations={chosen.violations} title={t.violationsTitle} />
                  )}
                  {tried && problem && (
                    <p role="alert" className="text-xs font-medium text-destructive">
                      {problem}
                    </p>
                  )}
                  <ApiErrorNotice title={t.failed} error={declare.error} />
                </>
              )}
            </DialogBody>
            <DialogFooter>
              <Button variant="ghost" className="mr-auto" onClick={() => onOpenChange(false)}>
                {fr.common.cancel}
              </Button>
              {step > 0 && (
                <Button variant="outline" onClick={() => setStep(step - 1)} disabled={declare.isPending}>
                  {t.previous}
                </Button>
              )}
              {step < STEPS.length - 1 ? (
                <Button onClick={() => setStep(step + 1)} disabled={!canContinue}>
                  {t.next}
                </Button>
              ) : (
                <Button onClick={() => void confirm()} disabled={declare.isPending}>
                  {declare.isPending && <Spinner className="text-current" />}
                  {declare.isPending ? t.confirming : t.confirm}
                </Button>
              )}
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
