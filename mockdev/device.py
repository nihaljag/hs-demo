"""MockNV5: a simulated NVMe SSD for HealthSentinel demos.

The drive has a physical-ish internal state (NAND wear, spare blocks, controller, thermals) that
evolves as a test workload runs. It reports what a real drive reports: the NVMe SMART / Health
Information log (page 02h) in `nvme smart-log -o json` form, and an error-information log.

Failure modes can be injected. Each has a precursor phase that starts at `onset_h` and the drive
dies (stops answering) at `fail_h`, both in hours of device test time:
  nand_degradation       media/data-integrity errors accelerate, spare erodes, more ECC heat
  spare_depletion        worn-out drive retires blocks until spare drops below threshold
  thermal_runaway        temperature climbs, throttling cuts throughput, critical-temp time accrues
  controller_instability error-log bursts, resets (unsafe shutdowns), busy time without throughput
  sudden_death           no precursor at all (unpredictable by design)

Standard library only.
"""
from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field

FAILURE_MODES = ["nand_degradation", "spare_depletion", "thermal_runaway", "controller_instability", "sudden_death"]
GB_TO_DATA_UNITS = 1e9 / 512_000.0          # NVMe data unit = 1000 x 512 bytes
GB_TO_CMDS = 1e9 / (128 * 1024)             # 128 KiB average I/O
WCTEMP_C, CCTEMP_C = 70.0, 80.0             # warning / critical composite temperature
SPARE_THRESHOLD = 10


@dataclass
class Workload:
    name: str
    write_gbph: float           # host writes per hour
    read_factor: float          # reads relative to writes
    power_cycles_per_h: float = 0.0
    unsafe_fraction: float = 0.0
    on_fraction: float = 1.0    # share of time powered (power-cycle tests are off part of the time)

    @staticmethod
    def for_test(test: str, rng: random.Random) -> "Workload":
        if test == "endurance":
            return Workload(test, rng.uniform(150, 300), rng.uniform(0.4, 1.0))
        if test == "combined_stress":
            return Workload(test, rng.uniform(100, 200), rng.uniform(0.6, 1.4), 0.25, 0.15, 0.97)
        if test == "power_cycle":
            return Workload(test, rng.uniform(20, 60), rng.uniform(0.8, 1.6), 2.0, 0.25, 0.85)
        if test == "retention":
            return Workload(test, rng.uniform(2, 8), rng.uniform(2.0, 6.0))
        raise ValueError(f"unknown test type {test}")


@dataclass
class Fault:
    mode: str
    onset_h: float              # precursor starts (device test hours)
    fail_h: float               # drive stops answering
    severity: float = 1.0

    def progress(self, t: float) -> float:
        if self.mode == "sudden_death" or t < self.onset_h:
            return 0.0
        return min(1.0, (t - self.onset_h) / max(1e-6, self.fail_h - self.onset_h))


@dataclass
class Event:
    """Benign lab events on a healthy drive (they must NOT cause alarms)."""
    kind: str                   # hvac_bump | media_blip | errlog_blip | spare_step
    start_h: float
    duration_h: float
    magnitude: float


@dataclass
class DriveState:
    serial: str
    model: str
    firmware: str
    capacity_tb: float
    t_h: float = 0.0                       # hours since this test started
    alive: bool = True
    ambient_c: float = 34.0
    phase: float = 0.0                     # daily HVAC cycle phase
    written_gb: float = 0.0
    read_gb: float = 0.0
    host_writes: float = 0.0
    host_reads: float = 0.0
    busy_min: float = 0.0
    poh: float = 0.0
    power_cycles: int = 0
    unsafe_shutdowns: int = 0
    media_errors: int = 0
    err_log_entries: int = 0
    warning_temp_min: float = 0.0
    critical_temp_min: float = 0.0
    spare: float = 100.0
    spare_offset: float = 0.0
    pct_used0: float = 0.0
    temp_c: float = 35.0
    thermal_gain: float = 0.0              # per-drive strength of a thermal runaway
    error_log: list = field(default_factory=list)


class MockNvmeDrive:
    def __init__(self, serial: str, seed: int, *, capacity_tb: float = 1.92, age_hours: float = 0.0,
                 pct_used: float | None = None, fault: Fault | None = None, events: list[Event] | None = None,
                 firmware: str = "MK5Q1B07"):
        self.rng = random.Random(seed)
        r = self.rng
        pct = pct_used if pct_used is not None else r.uniform(0, 35)
        hist_gb = age_hours * r.uniform(5, 60)
        self.s = DriveState(serial=serial, model=f"MOCK-NV5 {capacity_tb:g}TB", firmware=firmware,
                            capacity_tb=capacity_tb, ambient_c=33 + r.uniform(-3, 4), phase=r.uniform(0, 24),
                            written_gb=hist_gb, read_gb=hist_gb * 1.3, host_writes=hist_gb * GB_TO_CMDS,
                            host_reads=hist_gb * 1.3 * GB_TO_CMDS * 1.4, busy_min=age_hours * 60 * 0.15,
                            poh=age_hours, power_cycles=int(r.uniform(10, 800)), unsafe_shutdowns=int(r.uniform(0, 30)),
                            media_errors=r.choice([0, 0, 0, 1, 2]), err_log_entries=int(r.uniform(0, 50)),
                            pct_used0=pct, thermal_gain=r.uniform(35, 50))
        self.fault = fault
        self.events = events or []

    # ------------------------------------------------------------------ physics
    def _poisson(self, lam: float) -> int:
        if lam <= 0:
            return 0
        if lam > 30:
            return max(0, int(round(self.rng.gauss(lam, math.sqrt(lam)))))
        L, k, p = math.exp(-lam), 0, 1.0
        while True:
            p *= self.rng.random()
            if p <= L:
                return k
            k += 1

    def _binomial(self, n: int, p: float) -> int:
        return sum(1 for _ in range(n) if self.rng.random() < p)

    def _event(self, kind: str) -> float:
        t = self.s.t_h
        return sum(e.magnitude for e in self.events if e.kind == kind and e.start_h <= t < e.start_h + e.duration_h)

    def tick(self, dt_h: float, w: Workload) -> None:
        """Advance the drive by dt_h hours of test time under workload w."""
        s, r = self.s, self.rng
        if not s.alive:
            return
        s.t_h += dt_h
        f = self.fault
        mode = f.mode if f else None
        p = f.progress(s.t_h) if f else 0.0
        sev = f.severity if f else 1.0
        steps = dt_h * 6.0                                  # rates below are per 10-minute step

        thr = w.write_gbph * math.exp(r.gauss(0, 0.15))
        if w.name == "retention" and s.t_h < 6:
            thr = r.uniform(150, 250)                       # initial fill, then hold
        if mode == "thermal_runaway":
            thr *= 1 - 0.65 * sev * p ** 1.3
        if mode == "controller_instability" and r.random() < (0.02 + 0.35 * p * sev):
            thr *= r.uniform(0.0, 0.3)
        thr = max(0.0, thr)
        w_gb = thr * dt_h
        r_gb = w_gb * w.read_factor * math.exp(r.gauss(0, 0.2))
        s.written_gb += w_gb
        s.read_gb += r_gb
        s.host_writes += w_gb * GB_TO_CMDS
        s.host_reads += r_gb * GB_TO_CMDS * 1.4

        busy = min(0.95, 0.05 + (thr + 0.5 * r_gb / max(dt_h, 1e-6)) / 600.0)
        if mode == "controller_instability":
            busy += 0.5 * sev * p ** 1.5 * r.random()
        if mode == "thermal_runaway":
            busy += 0.3 * p
        s.busy_min += min(1.0, busy) * dt_h * 60

        cycles = self._poisson(w.power_cycles_per_h * dt_h)
        unsafe = self._binomial(cycles, w.unsafe_fraction)
        if mode == "controller_instability":
            resets = self._poisson((0.01 + 0.5 * sev * p ** 2) * steps)
            cycles += resets
            unsafe += resets
        s.power_cycles += cycles
        s.unsafe_shutdowns += unsafe
        s.poh += dt_h * w.on_fraction

        hod = (s.t_h + s.phase) % 24
        temp = (s.ambient_c + 9 * min(1.3, thr / 300) + 2.0 * math.sin(2 * math.pi * hod / 24) + r.gauss(0, 0.8)
                + self._event("hvac_bump"))
        if mode == "thermal_runaway":
            temp += sev * s.thermal_gain * p ** 1.5
        if mode == "nand_degradation":
            temp += 4 * p
        s.temp_c = temp
        if temp >= WCTEMP_C:
            s.warning_temp_min += dt_h * 60
        if temp >= CCTEMP_C:
            s.critical_temp_min += dt_h * 60

        lam_media = 0.0008
        if mode == "nand_degradation":
            lam_media += 4.0 * sev * p ** 2.5
        elif mode == "spare_depletion":
            lam_media += 0.8 * sev * p ** 2
        elif mode == "thermal_runaway":
            lam_media += 0.6 * p ** 3
        elif mode == "controller_instability":
            lam_media += 0.15 * p ** 2
        lam_media += self._event("media_blip")
        new_media = self._poisson(lam_media * steps)
        s.media_errors += new_media

        lam_err = 0.003 + new_media / max(steps, 1e-6) * r.uniform(1.0, 2.0) + self._event("errlog_blip")
        if mode == "controller_instability":
            lam_err += 0.02 + 5.0 * sev * p ** 2
        new_err = self._poisson(lam_err * steps)
        for _ in range(min(new_err, 4)):
            self._log_error(mode, p)
        s.err_log_entries += new_err

        if mode == "spare_depletion":
            s.spare = 100 - 93.0 * p ** 2.2
        elif mode == "nand_degradation":
            s.spare = 100 - 10.0 * sev * p ** 2
        s.spare_offset = self._event("spare_step")

        if f and s.t_h >= f.fail_h:
            s.alive = False                                  # drops off the bus

    def _log_error(self, mode: str | None, p: float) -> None:
        s, r = self.s, self.rng
        if mode == "nand_degradation" or (mode is None and r.random() < 0.5):
            status, desc = "0x281", "Unrecovered Read Error"
        elif mode == "controller_instability":
            status, desc = r.choice([("0x4", "Data Transfer Error"), ("0x371", "Command Abort Requested"),
                                     ("0x6", "Internal Error")])
        elif mode == "thermal_runaway":
            status, desc = "0x6", "Internal Error"
        else:
            status, desc = "0x2", "Invalid Field in Command"
        s.error_log.append({"error_count": s.err_log_entries + 1, "sqid": r.randint(1, 8), "cmdid": hex(r.randint(0, 0xffff)),
                            "status_field": status, "status": desc, "lba": r.randint(0, int(s.capacity_tb * 1.9e9)),
                            "nsid": 1, "t_h": round(s.t_h, 2)})
        del s.error_log[:-64]

    # ------------------------------------------------------------------ what the host sees
    @property
    def alive(self) -> bool:
        return self.s.alive

    def spare_pct(self) -> int:
        return max(0, int(round(self.s.spare - self.s.spare_offset)))

    def smart_log(self) -> dict:
        """`nvme smart-log /dev/nvmeX -o json` (nvme-cli 2.x field names; temperature in Kelvin)."""
        s = self.s
        tbw_tb = s.capacity_tb * 600
        pct = int(s.pct_used0 + (s.written_gb / 1000.0) / tbw_tb * 100)
        spare = self.spare_pct()
        cw = (1 if spare < SPARE_THRESHOLD else 0) | (2 if s.temp_c >= CCTEMP_C else 0)
        if self.fault and self.fault.mode == "nand_degradation" and self.fault.progress(s.t_h) > 0.97 and self.fault.severity > 1.0:
            cw |= 4
        return {
            "critical_warning": cw,
            "temperature": int(round(s.temp_c + 273.15)),
            "avail_spare": spare,
            "spare_thresh": SPARE_THRESHOLD,
            "percent_used": pct,
            "endurance_grp_critical_warning_summary": 0,
            "data_units_read": int(s.read_gb * GB_TO_DATA_UNITS),
            "data_units_written": int(s.written_gb * GB_TO_DATA_UNITS),
            "host_read_commands": int(s.host_reads),
            "host_write_commands": int(s.host_writes),
            "controller_busy_time": int(s.busy_min),
            "power_cycles": s.power_cycles,
            "power_on_hours": int(s.poh),
            "unsafe_shutdowns": s.unsafe_shutdowns,
            "media_errors": s.media_errors,
            "num_err_log_entries": s.err_log_entries,
            "warning_temp_time": int(s.warning_temp_min),
            "critical_comp_time": int(s.critical_temp_min),
            "thm_temp1_trans_count": 0,
            "thm_temp2_trans_count": 0,
            "thm_temp1_total_time": 0,
            "thm_temp2_total_time": 0,
        }

    def error_log(self, entries: int = 16) -> dict:
        """`nvme error-log /dev/nvmeX -o json`."""
        return {"errors": list(reversed(self.s.error_log[-entries:]))}

    def id_ctrl(self) -> dict:
        s = self.s
        return {"sn": s.serial, "mn": s.model, "fr": s.firmware, "tnvmcap": int(s.capacity_tb * 1e12),
                "wctemp": int(WCTEMP_C + 273), "cctemp": int(CCTEMP_C + 273)}

    def telemetry_blob(self) -> bytes:
        """Stand-in for `nvme telemetry-log`: an opaque vendor blob (deterministic bytes)."""
        seed = sum(map(ord, self.s.serial)) + int(self.s.t_h * 6)
        rr = random.Random(seed)
        return b"MOCKTLM1" + bytes(rr.getrandbits(8) for _ in range(4096))

    # ------------------------------------------------------------------ persistence
    def to_dict(self) -> dict:
        return {"state": asdict(self.s), "fault": asdict(self.fault) if self.fault else None,
                "events": [asdict(e) for e in self.events]}
