"""
╔══════════════════════════════════════════════════════════════════════════════╗
║   MAS ЛОГІСТИКА — Blackboard Architecture + Autonomous Agents               ║
║   Автономні агенти з внутрішньою моделлю світу, плануванням, пам'яттю 

   
 «Мультиагентна система управління потоком задач на основі архітектури Blackboard»║
╠══════════════════════════════════════════════════════════════════════════════╣
║                                                                              ║
║  ПРИНЦИП РОБОТИ АГЕНТА:                                                     ║
║    Агент будує WorldModel → планує маршрут → виконує →                      ║
║    оновлює Memory → коригує поведінку                                       ║
║                                                                              ║
║  КОМПОНЕНТИ АГЕНТА:                                                         ║
║    WorldModel  — власна карта замовлень та агентів                          ║
║    Memory      — досвід: конфліктні зони, швидкість, маршрути               ║
║    RoutePlanner— TSP nearest-neighbor оптимізація маршруту                  ║
║    Frame       — фрейм-слоти (ID, oBG, CON, ACT, STA) для Blackboard       ║
║                                                                              ║
║  АГЕНТИ:                                                                     ║
║    🚗 AutonomousDriverAgent — планує маршрути самостійно                    ║
║                                                                              ║
║  ДОПОМІЖНІ ІНСТРУМЕНТИ:                                                     ║
║    📊 Monitor — спостереження за агентами: KPI + фрейми                     ║
║                                                                              ║
║  Координація через Blackboard: propose/accept обмін замовленнями            ║
╚══════════════════════════════════════════════════════════════════════════════╝
"""

import random
import threading
import time
import math
from typing import Optional
from dataclasses import dataclass, field
from enum import Enum

# ─── Налаштування ─────────────────────────────────────────────────────────────
SEED             = 42
NUM_DRIVERS      = 3
NUM_ORDERS       = 10
TRAVEL_SPEED     = 20        # ум.од./с
TICK             = 0.1       # с між циклами агента
OVERLOAD_LIMIT   = 3         # замовлень у плані → "перевантажений"
ZONE_BUFFER      = 15        # мін. відстань між цілями різних агентів
SIM_TIMEOUT      = 60        # максимум секунд симуляції
DYNAMIC_ORDERS   = [(8.0, 3)]
WORLD_MODEL_TTL  = 10.0      # с — після цього WorldModel вважається застарілою

random.seed(SEED)
_START = 0.0

CITIES   = ["Київ","Харків","Одеса","Дніпро","Запоріжжя",
            "Львів","Вінниця","Полтава","Черкаси","Суми",
            "Луцьк","Рівне","Тернопіль","Житомир","Ужгород"]
PRODUCTS = ["електроніка","одяг","продукти","меблі","ліки","будматеріали"]

# ─── Утиліти ──────────────────────────────────────────────────────────────────
_plock = threading.Lock()

def now() -> float:
    return time.time() - _START

def dist(a, b) -> float:
    return math.hypot(a[0]-b[0], a[1]-b[1])

def log(who: str, msg: str):
    with _plock:
        print(f"[{now():5.1f}s]  {who:<22} {msg}")


# ═══════════════════════════════════════════════════════════════════════════════
# ФРЕЙМ-СЛОТИ АГЕНТА
# ═══════════════════════════════════════════════════════════════════════════════

class AgentStatus(str, Enum):
    IDLE    = "IDLE"
    ACTIVE  = "ACTIVE"
    BLOCKED = "BLOCKED"
    DONE    = "DONE"


@dataclass
class AgentFrame:
    """
    Фрейм-слоти агента — публікуються на Blackboard.

    Слоти:
      ID  — унікальний ідентифікатор
      oBG — поточна ціль (objective/goal)
      CON — умова активації (condition)
      ACT — поточна дія (action)
      STA — стан виконання (status)
    """
    ID:  int
    oBG: str          = "очікування"
    CON: str          = "немає"
    ACT: str          = "ініціалізація"
    STA: AgentStatus  = AgentStatus.IDLE
    updated_at: float = field(default_factory=now)

    def update(self, oBG=None, CON=None, ACT=None, STA=None):
        if oBG is not None: self.oBG = oBG
        if CON is not None: self.CON = CON
        if ACT is not None: self.ACT = ACT
        if STA is not None: self.STA = STA
        self.updated_at = now()

    def __str__(self):
        return (f"[ID={self.ID} | oBG='{self.oBG}' | "
                f"CON='{self.CON}' | ACT='{self.ACT}' | STA={self.STA.value}]")


# ═══════════════════════════════════════════════════════════════════════════════
# АВТОНОМНІ КОМПОНЕНТИ АГЕНТА
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class OrderSnapshot:
    """Локальна копія замовлення у WorldModel агента."""
    id:       int
    city:     str
    product:  str
    pos:      tuple
    priority: int
    status:   str
    seen_at:  float = field(default_factory=now)


@dataclass
class WorldModel:
    """
    Внутрішня модель світу агента.

    Агент підтримує ВЛАСНУ карту замовлень — оновлює її
    інкрементально через події і лише іноді робить повну синхронізацію.

    Ключові властивості:
      - незалежність від Blackboard (продовжує роботу якщо BB недоступний)
      - confidence — агент знає наскільки актуальні його знання
    """
    known_orders:   dict[int, OrderSnapshot] = field(default_factory=dict)
    known_targets:  dict[int, tuple]         = field(default_factory=dict)
    last_full_sync: float                    = 0.0
    confidence:     float                    = 1.0

    def is_stale(self) -> bool:
        return (now() - self.last_full_sync) > WORLD_MODEL_TTL

    def get_free_orders(self) -> list[OrderSnapshot]:
        return [o for o in self.known_orders.values() if o.status == "FREE"]

    def mark_taken(self, order_id: int, by_other: bool = False):
        if order_id in self.known_orders:
            self.known_orders[order_id].status = "TAKEN"
            if by_other:
                # Наша модель виявилась неточною — знижуємо впевненість
                self.confidence = max(0.3, self.confidence - 0.1)

    def mark_done(self, order_id: int):
        self.known_orders.pop(order_id, None)

    def add_or_update(self, snap: OrderSnapshot):
        self.known_orders[snap.id] = snap


@dataclass
class Memory:
    """
    Пам'ять агента — накопичений досвід агента.

    Агент пам'ятає де були зонові конфлікти і уникає їх наперед
    при плануванні наступного маршруту.

    Також коригує оцінку швидкості на основі реальних даних —
    тобто планує більш точно з кожною доставкою.
    """
    completed_orders:  int   = 0
    total_distance:    float = 0.0
    avg_speed_factor:  float = 1.0   # коригується з досвіду
    conflict_zones:    set   = field(default_factory=set)
    zone_hit_count:    dict  = field(default_factory=dict)
    successful_routes: list  = field(default_factory=list)

    def record_conflict(self, pos: tuple):
        zone = (round(pos[0] / 10) * 10, round(pos[1] / 10) * 10)
        self.conflict_zones.add(zone)
        self.zone_hit_count[zone] = self.zone_hit_count.get(zone, 0) + 1

    def is_conflict_zone(self, pos: tuple) -> bool:
        zone = (round(pos[0] / 10) * 10, round(pos[1] / 10) * 10)
        return zone in self.conflict_zones

    def conflict_score(self, pos: tuple) -> int:
        zone = (round(pos[0] / 10) * 10, round(pos[1] / 10) * 10)
        return self.zone_hit_count.get(zone, 0)

    def record_completion(self, route_ids: list, elapsed: float, distance: float):
        self.completed_orders += len(route_ids)
        self.total_distance += distance
        if distance > 0 and elapsed > 0:
            actual = distance / elapsed
            self.avg_speed_factor = (
                self.avg_speed_factor * 0.8 + (actual / TRAVEL_SPEED) * 0.2
            )
        self.successful_routes.append((route_ids, elapsed))
        if len(self.successful_routes) > 20:
            self.successful_routes.pop(0)

    def estimate_travel_time(self, distance: float) -> float:
        effective = TRAVEL_SPEED * max(0.5, self.avg_speed_factor)
        return distance / effective


# ═══════════════════════════════════════════════════════════════════════════════
# ПЛАНУВАЛЬНИК МАРШРУТУ (TSP Nearest Neighbor)
# ═══════════════════════════════════════════════════════════════════════════════

class RoutePlanner:
    """
    Планувальник маршруту агента.

    Алгоритм Nearest Neighbor TSP:
      1. Старт з поточної позиції агента
      2. Завжди обирати найвигідніше наступне замовлення
         (з урахуванням пріоритету + відстані + штрафу за конфліктну зону)
      3. Повторювати поки є слоти

    Агент захоплює ВЕСЬ маршрут одразу.
    """

    def __init__(self, memory: Memory):
        self.memory = memory

    def plan_route(self,
                   current_pos: tuple,
                   candidates: list[OrderSnapshot],
                   max_orders: int = OVERLOAD_LIMIT) -> list[OrderSnapshot]:
        if not candidates:
            return []

        pool = list(candidates)
        route = []
        pos = current_pos

        while pool and len(route) < max_orders:
            def nn_score(o: OrderSnapshot) -> float:
                d = dist(pos, o.pos) + 1
                conflict_penalty = self.memory.conflict_score(o.pos) * 5
                return (o.priority * 40) / (d + conflict_penalty)

            best = max(pool, key=nn_score)
            route.append(best)
            pool.remove(best)
            pos = best.pos

        return route

    def estimate_route_cost(self, start: tuple, route: list[OrderSnapshot]) -> float:
        """Загальна відстань маршруту: туди + назад на склад після кожної доставки."""
        depot = (50.0, 50.0)
        total = 0.0
        pos = start
        for order in route:
            total += dist(pos, order.pos)
            total += dist(order.pos, depot)
            pos = depot
        return total


# ═══════════════════════════════════════════════════════════════════════════════
# BLACKBOARD — спільний інформаційний простір
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class Order:
    id:       int
    city:     str
    product:  str
    pos:      tuple
    priority: int    = 1
    status:   str    = "FREE"
    owner:    Optional[int] = None
    added_at: float  = field(default_factory=now)


@dataclass
class DriverState:
    id:       int
    name:     str
    pos:      tuple
    status:   str  = "IDLE"
    queue:    list = field(default_factory=list)
    done:     int  = 0
    distance: float = 0.0
    target:   Optional[tuple] = None
    # Агент публікує весь план — для координації з іншими агентами
    planned_positions: list = field(default_factory=list)


class Blackboard:
    """
    Спільний інформаційний простір — серце MAS.

    Агенти не спілкуються напряму.
    Вони ЧИТАЮТЬ і ПИШУТЬ сюди, і реагують на зміни.

      proposals — пропозиції обміну замовленнями між агентами:
                  агенти самі пропонують обмін через propose_swap(),
                  інші підхоплюють через accept_swap() — без посередника.
    """

    def __init__(self):
        self._lock     = threading.RLock()
        self.orders:   dict[int, Order]       = {}
        self.drivers:  dict[int, DriverState] = {}
        self.frames:   dict[int, AgentFrame]  = {}
        self.proposals: dict[int, dict]       = {}   # order_id → пропозиція обміну
        self.events:   list[dict]             = []
        self._next_order_id = 0
        self.goal_total     = 0
        self.goal_done      = 0
        self.goal_reached   = False

    # ── Фрейм-слоти ───────────────────────────────────────────────────────────

    def publish_frame(self, frame: AgentFrame):
        with self._lock:
            self.frames[frame.ID] = frame
            self._write_event("FRAME_UPDATED", {
                "agent_id": frame.ID, "oBG": frame.oBG,
                "CON": frame.CON, "ACT": frame.ACT, "STA": frame.STA.value,
            })

    def get_frame(self, agent_id: int) -> Optional[AgentFrame]:
        with self._lock:
            return self.frames.get(agent_id)

    def get_frames_snapshot(self) -> dict[int, AgentFrame]:
        with self._lock:
            return dict(self.frames)

    # ── Обмін замовленнями між агентами ──────────────────────────────────────

    def propose_swap(self, from_driver: int, order_id: int, reason: str):
        """Агент пропонує відмовитись від замовлення — інші можуть підхопити."""
        with self._lock:
            self.proposals[order_id] = {
                "from": from_driver, "reason": reason, "ts": now()
            }
            self._write_event("SWAP_PROPOSED", {
                "order_id": order_id, "from_driver": from_driver, "reason": reason
            })

    def accept_swap(self, order_id: int, accepting_driver: int) -> bool:
        """Інший агент підхоплює запропоноване замовлення."""
        with self._lock:
            prop = self.proposals.get(order_id)
            if not prop:
                return False
            o = self.orders.get(order_id)
            if not o or o.status != "TAKEN":
                return False
            del self.proposals[order_id]
            self._write_event("SWAP_ACCEPTED", {
                "order_id": order_id,
                "from_driver": prop["from"],
                "to_driver": accepting_driver,
            })
            return True

    def get_open_proposals(self) -> dict[int, dict]:
        with self._lock:
            return dict(self.proposals)

    # ── Замовлення ────────────────────────────────────────────────────────────

    def add_order(self, city, product, pos, priority=1) -> int:
        with self._lock:
            oid = self._next_order_id
            self._next_order_id += 1
            self.orders[oid] = Order(id=oid, city=city, product=product,
                                     pos=pos, priority=priority)
            self.goal_total += 1
            self._write_event("ORDER_ADDED", {
                "order_id": oid, "city": city, "priority": priority,
                "product": product, "goal_total": self.goal_total,
            })
            return oid

    def take_order(self, order_id: int, driver_id: int) -> bool:
        with self._lock:
            o = self.orders.get(order_id)
            if o and o.status == "FREE":
                o.status = "TAKEN"
                o.owner  = driver_id
                self._write_event("ORDER_TAKEN", {
                    "order_id": order_id, "driver_id": driver_id,
                    "city": o.city, "priority": o.priority
                })
                return True
            return False

    def activate_order(self, order_id: int):
        with self._lock:
            o = self.orders.get(order_id)
            if o:
                o.status = "ACTIVE"
                self._write_event("ORDER_ACTIVE", {
                    "order_id": order_id, "driver_id": o.owner, "city": o.city
                })

    def complete_order(self, order_id: int):
        with self._lock:
            o = self.orders.get(order_id)
            if o:
                o.status = "DONE"
                self.goal_done += 1
                remaining = self.goal_total - self.goal_done
                self._write_event("ORDER_DONE", {
                    "order_id": order_id, "driver_id": o.owner,
                    "city": o.city, "time": round(now() - o.added_at, 1),
                    "goal_done": self.goal_done, "goal_total": self.goal_total,
                    "remaining": remaining,
                })
                if remaining == 0 and not self.goal_reached:
                    self.goal_reached = True
                    self._write_event("GOAL_REACHED", {
                        "total": self.goal_total, "elapsed": round(now(), 1),
                    })

    def release_order(self, order_id: int):
        with self._lock:
            o = self.orders.get(order_id)
            if o and o.status == "TAKEN":
                prev = o.owner
                o.status = "FREE"
                o.owner  = None
                self._write_event("ORDER_RELEASED", {
                    "order_id": order_id, "prev_driver": prev, "city": o.city
                })

    # ── Стан драйверів ────────────────────────────────────────────────────────

    def register_driver(self, state: DriverState):
        with self._lock:
            self.drivers[state.id] = state

    def update_driver(self, driver_id: int, **kwargs):
        with self._lock:
            d = self.drivers.get(driver_id)
            if not d:
                return
            old_status = d.status
            for k, v in kwargs.items():
                setattr(d, k, v)
            if "queue" in kwargs:
                qlen = len(kwargs["queue"])
                if qlen == 0:
                    d.status = "IDLE"
                elif qlen >= OVERLOAD_LIMIT:
                    d.status = "OVERLOAD"
                else:
                    d.status = "BUSY"
                if d.status != old_status:
                    self._write_event("DRIVER_STATUS", {
                        "driver_id": driver_id, "name": d.name,
                        "old": old_status, "new": d.status, "queue": qlen
                    })

    def get_free_orders(self) -> list[Order]:
        with self._lock:
            return [o for o in self.orders.values() if o.status == "FREE"]

    def get_all_orders_snapshot(self) -> list[Order]:
        with self._lock:
            return list(self.orders.values())

    def get_driver_targets(self, exclude_id: int) -> list[tuple]:
        with self._lock:
            return [d.target for did, d in self.drivers.items()
                    if did != exclude_id and d.target]

    def get_driver_planned_positions(self, exclude_id: int) -> list[tuple]:
        """Всі заплановані позиції інших агентів (повний маршрут, не тільки поточна ціль)."""
        with self._lock:
            result = []
            for did, d in self.drivers.items():
                if did != exclude_id:
                    result.extend(d.planned_positions)
            return result

    def stats(self) -> dict:
        with self._lock:
            s = {"FREE": 0, "TAKEN": 0, "ACTIVE": 0, "DONE": 0}
            for o in self.orders.values():
                s[o.status] = s.get(o.status, 0) + 1
            return s

    def _write_event(self, etype: str, data: dict):
        self.events.append({"type": etype, "ts": now(), **data})

    def get_events_since(self, since_ts: float) -> list[dict]:
        with self._lock:
            return [e for e in self.events if e["ts"] > since_ts]


# ═══════════════════════════════════════════════════════════════════════════════
# АВТОНОМНИЙ АГЕНТ-ВОДІЙ
# ═══════════════════════════════════════════════════════════════════════════════

DRIVER_ICONS = ["🔴", "🟢", "🔵"]


class AutonomousDriverAgent(threading.Thread):
    """
    Агент-водій.

    Цикл роботи:
      тік → оновлює WorldModel (якщо застаріла або нові події)
          → перевіряє пропозиції обміну від інших агентів
          → RoutePlanner будує маршрут через N замовлень
          → захоплює весь маршрут одразу
          → якщо перевантажений — сам пропонує обмін
          → виконує → оновлює Memory → коригує поведінку
    """

    def __init__(self, driver_id: int, name: str, bb: Blackboard,
                 stop_evt: threading.Event):
        super().__init__(daemon=True)
        self.id       = driver_id
        self.name     = name
        self.icon     = DRIVER_ICONS[driver_id % len(DRIVER_ICONS)]
        self.bb       = bb
        self.stop_evt = stop_evt
        self.pos      = (50.0, 50.0)
        self.queue:   list[int] = []
        self._last_event_ts = 0.0
        self._plan_dirty    = True

        # ── Компоненти автономності ──────────────────────────────────────────
        self.world_model   = WorldModel()
        self.memory        = Memory()
        self.route_planner = RoutePlanner(self.memory)

        # ── Фрейм ────────────────────────────────────────────────────────────
        self.frame = AgentFrame(
            ID  = driver_id,
            oBG = "автономна_доставка_замовлень",
            CON = "ініціалізація",
            ACT = "побудова_world_model",
            STA = AgentStatus.IDLE,
        )

    def _publish_frame(self):
        self.bb.publish_frame(self.frame)

    # ══════════════════════════════════════════════════════════════════════════
    # ГОЛОВНИЙ ЦИКЛ
    # ══════════════════════════════════════════════════════════════════════════

    def run(self):
        self.bb.register_driver(DriverState(
            id=self.id, name=self.name, pos=self.pos
        ))

        self.frame.update(
            oBG = "автономна_доставка_замовлень",
            CON = "система_запущена",
            ACT = "початкова_синхронізація_world_model",
            STA = AgentStatus.IDLE,
        )
        self._publish_frame()
        log(f"{self.icon} {self.name}",
            f"▶ запущено (АВТОНОМНИЙ) | WorldModel + Memory + RoutePlanner")

        # Початкова синхронізація WorldModel
        self._sync_world_model(full=True)

        while not self.stop_evt.is_set():
            self._process_events()

            if not self.bb.goal_reached:
                # Повна синхронізація WorldModel якщо застаріла
                if self.world_model.is_stale():
                    self._sync_world_model(full=True)

                # Перевірити пропозиції обміну від інших агентів
                self._check_swap_proposals()

                # Перепланувати маршрут якщо щось змінилось
                if self._plan_dirty and len(self.queue) < OVERLOAD_LIMIT:
                    self._plan_and_claim()

                # Виконати перше замовлення у черзі
                self._execute_next()

            time.sleep(TICK)

        self.frame.update(ACT="зупинено", STA=AgentStatus.DONE)
        self._publish_frame()
        d = self.bb.drivers[self.id]
        log(f"{self.icon} {self.name}",
            f"■ зупинено | виконано={d.done} | пробіг={d.distance:.0f} "
            f"| пам'ять: конфліктних_зон={len(self.memory.conflict_zones)} "
            f"speed_factor={self.memory.avg_speed_factor:.2f}")

    # ══════════════════════════════════════════════════════════════════════════
    # WORLD MODEL — синхронізація
    # ══════════════════════════════════════════════════════════════════════════

    def _sync_world_model(self, full: bool = False):
        """
        Оновити внутрішню модель світу.

        full=True  → повна синхронізація (рідко, коли TTL вийшов)
        full=False → інкрементальне оновлення через події (дешево)
        """
        if not full:
            return

        orders = self.bb.get_all_orders_snapshot()
        self.world_model.known_orders.clear()
        for o in orders:
            if o.status != "DONE":
                snap = OrderSnapshot(
                    id=o.id, city=o.city, product=o.product,
                    pos=o.pos, priority=o.priority, status=o.status
                )
                self.world_model.known_orders[o.id] = snap

        self.world_model.last_full_sync = now()
        self.world_model.confidence = 1.0
        self._plan_dirty = True
        log(f"{self.icon} {self.name}",
            f"🗺  WorldModel: повна синхронізація | "
            f"знаю {len(self.world_model.known_orders)} замовлень "
            f"| confidence={self.world_model.confidence:.1f}")

    # ══════════════════════════════════════════════════════════════════════════
    # ОБРОБКА ПОДІЙ
    # ══════════════════════════════════════════════════════════════════════════

    def _process_events(self):
        events = self.bb.get_events_since(self._last_event_ts)
        if events:
            self._last_event_ts = now()

        for e in events:

            if e["type"] == "ORDER_ADDED":
                oid = e["order_id"]
                with self.bb._lock:
                    real_o = self.bb.orders.get(oid)
                if real_o:
                    snap = OrderSnapshot(
                        id=oid, city=real_o.city, product=real_o.product,
                        pos=real_o.pos, priority=real_o.priority, status="FREE"
                    )
                    self.world_model.add_or_update(snap)
                    self._plan_dirty = True
                    log(f"{self.icon} {self.name}",
                        f"🗺  WorldModel: +замовлення #{oid} ({e['city']}) "
                        f"→ перепланую маршрут")

            elif e["type"] == "ORDER_TAKEN" and e.get("driver_id") != self.id:
                oid = e["order_id"]
                self.world_model.mark_taken(oid, by_other=True)
                if oid in self.queue:
                    self.queue.remove(oid)
                    self.bb.update_driver(self.id, queue=self.queue)
                    self._plan_dirty = True
                    log(f"{self.icon} {self.name}",
                        f"🗺  WorldModel: #{oid} захопив інший агент "
                        f"(confidence={self.world_model.confidence:.1f}) "
                        f"→ перераховую маршрут")

            elif e["type"] == "ORDER_DONE":
                self.world_model.mark_done(e["order_id"])
                done, total = e["goal_done"], e["goal_total"]
                bar = "█" * done + "░" * (total - done)
                log(f"{self.icon} {self.name}",
                    f"🎯 ціль: [{bar}] {done}/{total}")

            elif e["type"] == "GOAL_REACHED":
                log(f"{self.icon} {self.name}",
                    f"🏁 ЦІЛЬ! Всі {e['total']} замовлень за {e['elapsed']}с")
                self.frame.update(
                    oBG = "ціль_досягнута",
                    CON = f"всі_{e['total']}_замовлень_виконано",
                    ACT = "завершення",
                    STA = AgentStatus.DONE,
                )
                self._publish_frame()

            elif e["type"] == "DRIVER_STATUS" and e.get("new") == "OVERLOAD":
                if e.get("driver_id") != self.id:
                    my_load = len(self.queue)
                    if my_load < OVERLOAD_LIMIT - 1:
                        log(f"{self.icon} {self.name}",
                            f"🤝 {e['name']} перевантажений "
                            f"| моя черга={my_load} → готовий прийняти обмін")

    # ══════════════════════════════════════════════════════════════════════════
    # ОБМІН ЗАМОВЛЕННЯМИ
    # ══════════════════════════════════════════════════════════════════════════

    def _check_swap_proposals(self):
        """
        Перевірити чи є пропозиції обміну від інших агентів.

        Перевантажений агент публікує пропозицію через propose_swap(),
        вільний агент підхоплює через accept_swap().
        """
        if len(self.queue) >= OVERLOAD_LIMIT:
            return

        proposals = self.bb.get_open_proposals()
        if not proposals:
            return

        for order_id, prop in proposals.items():
            if prop["from"] == self.id:
                continue

            with self.bb._lock:
                o = self.bb.orders.get(order_id)
            if not o or o.status != "TAKEN":
                continue

            # Консультуємо Memory — можливо ця зона проблемна?
            conflict_count = self.memory.conflict_score(o.pos)
            if conflict_count > 3:
                log(f"{self.icon} {self.name}",
                    f"🧠 Memory: #{order_id} ({o.city}) — "
                    f"зона з {conflict_count} конфліктами, відмовляюсь від обміну")
                continue

            if self.bb.accept_swap(order_id, self.id):
                with self.bb._lock:
                    o.owner = self.id
                    o.status = "TAKEN"
                    prev_d = self.bb.drivers.get(prop["from"])
                    if prev_d and order_id in prev_d.queue:
                        prev_d.queue.remove(order_id)

                self.queue.append(order_id)
                self.bb.update_driver(self.id, queue=self.queue, target=o.pos)
                self.world_model.mark_taken(order_id)
                self._plan_dirty = True

                log(f"{self.icon} {self.name}",
                    f"🤝 прийняв #{order_id} ({o.city}) від Driver#{prop['from']} "
                    f"| черга={len(self.queue)}")
                break

    def _maybe_propose_swap(self):
        """
        Якщо перевантажений — запропонувати обмін через Blackboard.
        """
        if len(self.queue) < OVERLOAD_LIMIT or len(self.queue) <= 1:
            return

        candidate_oid = self.queue[-1]
        with self.bb._lock:
            o = self.bb.orders.get(candidate_oid)
        if not o or o.status not in ("TAKEN",):
            return

        self.bb.propose_swap(
            self.id, candidate_oid,
            f"перевантажений (черга={len(self.queue)})"
        )
        log(f"{self.icon} {self.name}",
            f"📢 пропоную обмін: #{candidate_oid} ({o.city}) "
            f"| перевантажений, черга={len(self.queue)}")

    # ══════════════════════════════════════════════════════════════════════════
    # ПЛАНУВАННЯ МАРШРУТУ (TSP Nearest Neighbor)
    # ══════════════════════════════════════════════════════════════════════════

    def _plan_and_claim(self):
        """
        Планування і захоплення маршруту.

          1. Отримує вільні замовлення зі своєї WorldModel
          2. Відфільтровує зони інших агентів (враховує весь їх план)
          3. RoutePlanner будує оптимальний маршрут через N замовлень
          4. Захоплює весь маршрут одразу
          5. Публікує заплановані позиції → інші агенти їх бачать
        """
        if len(self.queue) >= OVERLOAD_LIMIT:
            self._maybe_propose_swap()
            return

        free_in_model = self.world_model.get_free_orders()
        if not free_in_model:
            if self.frame.STA != AgentStatus.IDLE:
                self.frame.update(
                    oBG = "очікування_нових_замовлень",
                    CON = "world_model.free_orders==0",
                    ACT = "очікування",
                    STA = AgentStatus.IDLE,
                )
                self._publish_frame()
            return

        # Врахувати весь план інших агентів
        other_planned = self.bb.get_driver_planned_positions(exclude_id=self.id)
        other_targets = self.bb.get_driver_targets(exclude_id=self.id)
        all_occupied  = other_planned + other_targets

        candidates = []
        for snap in free_in_model:
            if snap.id in self.queue:
                continue
            zone_conflict = any(dist(snap.pos, t) < ZONE_BUFFER for t in all_occupied)
            if zone_conflict:
                self.memory.record_conflict(snap.pos)  # запам'ятати в Memory!
                continue
            candidates.append(snap)

        if not candidates:
            self.frame.update(
                oBG = "очікування_розвільнення_зон",
                CON = "всі_зони_зайняті_планами_інших_агентів",
                ACT = "очікування",
                STA = AgentStatus.BLOCKED,
            )
            self._publish_frame()
            return

        # Будуємо оптимальний маршрут
        slots = OVERLOAD_LIMIT - len(self.queue)
        planned_route = self.route_planner.plan_route(
            self.pos, candidates, max_orders=slots
        )
        if not planned_route:
            return

        estimated_dist = self.route_planner.estimate_route_cost(self.pos, planned_route)
        estimated_time = self.memory.estimate_travel_time(estimated_dist)
        cities = [o.city for o in planned_route]

        log(f"{self.icon} {self.name}",
            f"🗺  RoutePlanner: [{' → '.join(cities)}] "
            f"~{estimated_dist:.0f}км / ~{estimated_time:.1f}с "
            f"(speed_factor={self.memory.avg_speed_factor:.2f})")

        # Захопити весь маршрут одразу
        claimed = []
        for snap in planned_route:
            self.frame.update(
                oBG = f"захопити_#{snap.id}_{snap.city}",
                CON = "route_planned AND order.status==FREE",
                ACT = f"take_order(#{snap.id})",
                STA = AgentStatus.ACTIVE,
            )
            self._publish_frame()

            if self.bb.take_order(snap.id, self.id):
                self.queue.append(snap.id)
                self.world_model.mark_taken(snap.id)
                claimed.append(snap)
            else:
                # Race condition — оновити WorldModel
                self.world_model.mark_taken(snap.id, by_other=True)
                log(f"{self.icon} {self.name}",
                    f"😤 #{snap.id} вже захопили "
                    f"(confidence={self.world_model.confidence:.1f})")

        if claimed:
            # Публікуємо весь план → інші агенти враховують при своєму плануванні
            planned_positions = [s.pos for s in claimed]
            self.bb.update_driver(self.id, queue=self.queue,
                                  target=claimed[0].pos,
                                  planned_positions=planned_positions)

            p_labels = {1: "зв", 2: "терм⚡", 3: "VIP👑"}
            details = [f"#{s.id}({s.city},{p_labels[s.priority]})" for s in claimed]
            log(f"{self.icon} {self.name}",
                f"✅ захопив маршрут: {', '.join(details)} | черга={len(self.queue)}")

            self.frame.update(
                oBG = f"виконую_маршрут_{len(self.queue)}_замовлень",
                CON = f"route_claimed AND queue={len(self.queue)}",
                ACT = f"рух_до_{claimed[0].city}",
                STA = AgentStatus.ACTIVE,
            )
            self._publish_frame()

        self._plan_dirty = False

    # ══════════════════════════════════════════════════════════════════════════
    # ВИКОНАННЯ ЗАМОВЛЕННЯ
    # ══════════════════════════════════════════════════════════════════════════

    def _execute_next(self):
        if not self.queue:
            return

        oid = self.queue[0]
        with self.bb._lock:
            order = self.bb.orders.get(oid)
        if not order:
            self.queue.pop(0)
            self._plan_dirty = True
            return

        d = dist(self.pos, order.pos)
        est_time = self.memory.estimate_travel_time(d)

        self.frame.update(
            oBG = f"доставити_#{oid}_{order.city}",
            CON = f"queue[0]=={oid} AND відстань={d:.0f}",
            ACT = f"рух_до_{order.city} (~{est_time:.1f}с за Memory)",
            STA = AgentStatus.ACTIVE,
        )
        self._publish_frame()
        self.bb.activate_order(oid)

        log(f"{self.icon} {self.name}",
            f"🚗 їду до #{oid} ({order.city}) | відстань={d:.0f} "
            f"| оцінка={est_time:.1f}с")

        start_t = now()
        time.sleep(d / TRAVEL_SPEED)
        actual_time = now() - start_t

        # Оновлюємо Memory на основі реального досвіду
        self.memory.record_completion([oid], actual_time, d)

        self.pos = order.pos
        with self.bb._lock:
            self.bb.drivers[self.id].distance += d
            self.bb.drivers[self.id].pos = self.pos

        # Повернення на склад
        back = dist(self.pos, (50.0, 50.0))
        self.frame.update(
            CON = f"order_#{oid}_доставлено",
            ACT = f"повернення_склад (~{self.memory.estimate_travel_time(back):.1f}с)",
        )
        self._publish_frame()
        log(f"{self.icon} {self.name}",
            f"📦 доставив #{oid} → {order.city} | Memory оновлено "
            f"speed_factor={self.memory.avg_speed_factor:.2f}")

        time.sleep(back / TRAVEL_SPEED)
        self.pos = (50.0, 50.0)
        with self.bb._lock:
            self.bb.drivers[self.id].distance += back
            self.bb.drivers[self.id].pos = self.pos
            self.bb.drivers[self.id].done += 1

        self.bb.complete_order(oid)
        self.queue.pop(0)

        # Після виконання — прибрати цю позицію з опублікованого плану
        remaining_positions = []
        if self.queue:
            with self.bb._lock:
                for qoid in self.queue:
                    ro = self.bb.orders.get(qoid)
                    if ro:
                        remaining_positions.append(ro.pos)

        self.bb.update_driver(
            self.id, queue=self.queue,
            target=remaining_positions[0] if remaining_positions else None,
            planned_positions=remaining_positions
        )

        self.frame.update(
            oBG = "очікування_наступного_замовлення",
            CON = f"order_#{oid}_завершено AND позиція=склад",
            ACT = "сканування_world_model",
            STA = AgentStatus.IDLE if not self.queue else AgentStatus.ACTIVE,
        )
        self._publish_frame()
        log(f"{self.icon} {self.name}",
            f"🏠 повернувся | виконано={self.bb.drivers[self.id].done} "
            f"| черга={len(self.queue)} | STA={self.frame.STA.value}")

        self._plan_dirty = True


# ═══════════════════════════════════════════════════════════════════════════════
# MONITOR — допоміжний інструмент спостереження за системою
# ═══════════════════════════════════════════════════════════════════════════════

class Monitor(threading.Thread):
    """
    Monitor — допоміжний інструмент спостереження за системою.
    Виводить звіт кожні 5с: KPI + фрейми агентів + стан їхньої Memory.
    Не є агентом — не приймає рішень і не взаємодіє з Blackboard як учасник.
    """

    def __init__(self, bb: Blackboard, drivers: list, stop_evt: threading.Event):
        super().__init__(daemon=True)
        self.bb       = bb
        self.drivers  = drivers   # посилання на агентів — для доступу до Memory
        self.stop_evt = stop_evt

    def run(self):
        log("📊 Monitor", "▶ запущено | звіт кожні 5с")

        while not self.stop_evt.is_set():
            time.sleep(5.0)
            if self.stop_evt.is_set():
                break
            if self.bb.goal_reached:
                log("📊 Monitor", "🏁 ціль досягнута — моніторинг завершено")
                break

            self._report()

        log("📊 Monitor", "■ зупинено")

    def _report(self):
        stats = self.bb.stats()
        with self.bb._lock:
            driver_states = list(self.bb.drivers.values())
            frames = dict(self.bb.frames)

        log("📊 Monitor", "── ЗРІЗ СТАНУ ──────────────────────────────")
        log("📊 Monitor",
            f"FREE={stats.get('FREE',0)} TAKEN={stats.get('TAKEN',0)} "
            f"ACTIVE={stats.get('ACTIVE',0)} DONE={stats.get('DONE',0)}")

        for d in driver_states:
            log("📊 Monitor",
                f"  {d.name}: статус={d.status} черга={len(d.queue)} "
                f"виконано={d.done} пробіг={d.distance:.0f}")

        # Фрейми агентів
        log("📊 Monitor", "── ФРЕЙМИ АГЕНТІВ ───────────────────────────")
        for aid, f in sorted(frames.items()):
            label = f"{DRIVER_ICONS[aid % len(DRIVER_ICONS)]} Driver#{aid}"
            log("📊 Monitor",
                f"  {label}: oBG='{f.oBG}' | CON='{f.CON}' | "
                f"ACT='{f.ACT}' | STA={f.STA.value}")

        # Memory кожного агента
        log("📊 Monitor", "── MEMORY АГЕНТІВ ───────────────────────────")
        for agent in self.drivers:
            m = agent.memory
            wm = agent.world_model
            log("📊 Monitor",
                f"  {agent.icon} {agent.name}: "
                f"виконано={m.completed_orders} "
                f"speed_factor={m.avg_speed_factor:.2f} "
                f"конфл_зони={len(m.conflict_zones)} "
                f"WM_confidence={wm.confidence:.1f} "
                f"WM_замовлень={len(wm.known_orders)}")

        # Відкриті пропозиції обміну
        proposals = self.bb.get_open_proposals()
        if proposals:
            log("📊 Monitor",
                f"── Відкриті пропозиції обміну: {len(proposals)} — "
                + ", ".join(f"#{oid}" for oid in proposals))

        # Алерт
        total = sum(stats.values())
        done  = stats.get("DONE", 0)
        if total > 0 and done / total < 0.2 and now() > 15:
            log("📊 Monitor",
                f"⚠️  АЛЕРТ: виконано лише {done}/{total} за {now():.0f}с")


# ═══════════════════════════════════════════════════════════════════════════════
# ГЕНЕРАТОР ДИНАМІЧНИХ ЗАМОВЛЕНЬ
# ═══════════════════════════════════════════════════════════════════════════════

class OrderGenerator(threading.Thread):
    def __init__(self, bb: Blackboard, stop_evt: threading.Event):
        super().__init__(daemon=True)
        self.bb       = bb
        self.stop_evt = stop_evt

    def run(self):
        for trigger_time, count in sorted(DYNAMIC_ORDERS):
            while now() < trigger_time:
                if self.stop_evt.is_set():
                    return
                time.sleep(0.2)

            log("🆕 Generator",
                f"── додаю {count} нових замовлень ──")
            for _ in range(count):
                city     = random.choice(CITIES)
                product  = random.choice(PRODUCTS)
                pos      = (random.randint(10, 90), random.randint(10, 90))
                priority = random.choice([1, 2, 3])
                oid = self.bb.add_order(city, product, pos, priority)
                p_label = {1: "звичайний", 2: "терміновий⚡", 3: "VIP👑"}[priority]
                log("🆕 Generator",
                    f"  → #{oid} | {city} | {product} | {p_label}")


# ═══════════════════════════════════════════════════════════════════════════════
# ГОЛОВНА ФУНКЦІЯ
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    global _START
    _START = time.time()

    print("=" * 70)
    print("  MAS ЛОГІСТИКА — Blackboard + Autonomous Agents")
    print(f"  Водіїв: {NUM_DRIVERS}  |  Замовлень: {NUM_ORDERS}")
    print(f"  Динамічні замовлення: {DYNAMIC_ORDERS}")
    print("=" * 70)
    print()
    print("  Кожен агент: WorldModel + Memory + RoutePlanner(TSP)")
    print("  Координація: propose/accept обмін замовленнями через Blackboard")
    print()

    bb = Blackboard()

    log("🏭 Warehouse", f"додаю {NUM_ORDERS} замовлень до Blackboard")
    for _ in range(NUM_ORDERS):
        city     = random.choice(CITIES)
        product  = random.choice(PRODUCTS)
        pos      = (random.randint(10, 90), random.randint(10, 90))
        priority = random.choice([1, 1, 2, 3])
        oid = bb.add_order(city, product, pos, priority)
        p_label = {1: "звичайний", 2: "терміновий⚡", 3: "VIP👑"}[priority]
        log("🏭 Warehouse", f"  #{oid} | {city} | {product} | {p_label}")

    print()
    log("🎯 System Goal",
        f"СПІЛЬНА ЦІЛЬ: виконати ВСІ {bb.goal_total} замовлень")
    print()

    stop_evt     = threading.Event()
    driver_names = ["Олексій", "Марія", "Іван"]

    drivers = [
        AutonomousDriverAgent(i, driver_names[i], bb, stop_evt)
        for i in range(NUM_DRIVERS)
    ]
    monitor   = Monitor(bb, drivers, stop_evt)
    generator = OrderGenerator(bb, stop_evt)

    monitor.start()
    generator.start()
    for d in drivers:
        d.start()

    deadline = time.time() + SIM_TIMEOUT
    while time.time() < deadline:
        if bb.goal_reached:
            time.sleep(0.5)
            break
        time.sleep(0.3)

    stop_evt.set()
    for d in drivers:
        d.join(timeout=3)

    elapsed = time.time() - _START
    stats   = bb.stats()

    print()
    print("=" * 70)
    print("  ПІДСУМКИ")
    print("=" * 70)
    print(f"  Час симуляції : {elapsed:.1f}с")
    print(f"  Замовлень     : всього={len(bb.orders)} | виконано={stats.get('DONE',0)}")
    print()
    with bb._lock:
        for d in bb.drivers.values():
            print(f"  {d.name:<12} виконано={d.done}  пробіг={d.distance:.0f}  статус={d.status}")
    print()

    print("  MEMORY КОЖНОГО АГЕНТА (накопичений досвід):")
    for agent in drivers:
        m = agent.memory
        print(f"  {agent.name:<12} "
              f"виконано={m.completed_orders}  "
              f"speed_factor={m.avg_speed_factor:.2f}  "
              f"конфл_зон={len(m.conflict_zones)}  "
              f"пробіг_пам={m.total_distance:.0f}")
    print()

    print("  ФІНАЛЬНІ ФРЕЙМИ АГЕНТІВ:")
    print(f"  {'ID':<6} {'oBG':<40} {'ACT':<40} STA")
    print("  " + "-" * 100)
    with bb._lock:
        for aid, f in sorted(bb.frames.items()):
            print(f"  {f.ID:<6} {f.oBG:<40} {f.ACT:<40} {f.STA.value}")
    print()

    print("  MAS-механізми що працювали:")
    print("  ✅ WorldModel      — кожен агент будував власну карту замовлень")
    print("  ✅ Memory          — досвід: конфліктні зони, коригування швидкості")
    print("  ✅ RoutePlanner    — TSP nearest-neighbor оптимізація маршруту")
    print("  ✅ propose/accept  — децентралізований обмін замовленнями")
    print("  ✅ planned_pos     — агенти публікували весь план для координації")
    print("  ✅ AgentFrame      — фрейм-слоти (ID, oBG, CON, ACT, STA)")
    print("  ✅ Blackboard      — спільний простір + журнал подій")
    print("  ✅ Monitor         — спостереження: KPI + фрейми + Memory агентів")
    print("  ✅ Динамічність    — нові замовлення під час роботи")
    print("=" * 70)


if __name__ == "__main__":
    main()



@dataclass
class Memory:
    completed_orders:  int   = 0
    total_distance:    float = 0.0
    avg_speed_factor:  float = 1.0
    conflict_zones:    set   = field(default_factory=set)
    zone_hit_count:    dict  = field(default_factory=dict)

    def record_conflict(self, pos: tuple):
        zone = (round(pos[0] / 10) * 10, round(pos[1] / 10) * 10)
        self.conflict_zones.add(zone)
        self.zone_hit_count[zone] = self.zone_hit_count.get(zone, 0) + 1

    def conflict_score(self, pos: tuple) -> int:
        zone = (round(pos[0] / 10) * 10, round(pos[1] / 10) * 10)
        return self.zone_hit_count.get(zone, 0)

    def record_completion(self, route_ids: list, elapsed: float, distance: float):
        self.completed_orders += len(route_ids)
        self.total_distance += distance
        if distance > 0 and elapsed > 0:
            actual = distance / elapsed
            self.avg_speed_factor = (
                self.avg_speed_factor * 0.8 + (actual / TRAVEL_SPEED) * 0.2
            )

    def estimate_travel_time(self, distance: float) -> float:
        effective = TRAVEL_SPEED * max(0.5, self.avg_speed_factor)
        return distance / effective