# Multi-Agent System for Task Flow Management Based on Blackboard Architecture

A multi-agent simulation in which several autonomous driver agents jointly deliver orders from a warehouse between cities of Ukraine. Agents coordinate through a shared information space — the Blackboard — work in parallel, plan routes independently, accumulate experience, and together reach a common goal.

## System Architecture Diagram

```mermaid
%%{init: {'flowchart': {'nodeSpacing': 15, 'rankSpacing': 50, 'subGraphTitleMargin': {'top': 5, 'bottom': 5}}}}%%
flowchart LR
    MON["📊 Monitor<br/>━━━━━━━<br/>system snapshot<br/>every 5 seconds<br/>passive observer"]

    OG["⚙️ OrderGenerator<br/>posts dynamic orders<br/>at t = 8s"]

    BB[("📋 BLACKBOARD<br/>━━━━━━━━━━━<br/>Shared Information Space<br/>orders • frames • events<br/>proposals • goal counters")]

    subgraph A1 ["🚗 Driver Agent: Oleksiy"]
        direction LR
        A1WM["🗺️ WorldModel<br/>local order map<br/>+ confidence"]
        A1MEM["🧠 Memory<br/>conflict zones<br/>speed factor"]
        A1RP["🛣️ RoutePlanner<br/>TSP nearest-<br/>neighbor"]
        A1FR["📝 Frame<br/>ID • oBG • CON<br/>ACT • STA"]
    end

    subgraph A2 ["🚗 Driver Agent: Maria"]
        direction LR
        A2WM["🗺️ WorldModel"]
        A2MEM["🧠 Memory"]
        A2RP["🛣️ RoutePlanner"]
        A2FR["📝 Frame"]
    end

    subgraph A3 ["🚗 Driver Agent: Ivan"]
        direction LR
        A3WM["🗺️ WorldModel"]
        A3MEM["🧠 Memory"]
        A3RP["🛣️ RoutePlanner"]
        A3FR["📝 Frame"]
    end

    MON -.->|reads state| BB
    OG -->|ORDER_ADDED| BB
    BB <==>|"events • claim<br/>frames • propose/accept"| A1
    BB <==>|"events • claim<br/>frames • propose/accept"| A2
    BB <==>|"events • claim<br/>frames • propose/accept"| A3

    style BB fill:#FFD93D,stroke:#B8860B,stroke-width:3px,color:#000
    style OG fill:#FFA552,stroke:#C2410C,stroke-width:2px,color:#000
    style MON fill:#86CFA0,stroke:#2F855A,stroke-width:3px,color:#000

    style A1 fill:#DBEAFE,stroke:#1D4ED8,stroke-width:2px,color:#000
    style A2 fill:#FCE7F3,stroke:#BE185D,stroke-width:2px,color:#000
    style A3 fill:#E0E7FF,stroke:#4338CA,stroke-width:2px,color:#000

    style A1WM fill:#A8DADC,stroke:#457B9D,color:#000
    style A1MEM fill:#D4B8E8,stroke:#7B5BAA,color:#000
    style A1RP fill:#B5EAD7,stroke:#4F9D69,color:#000
    style A1FR fill:#FFB5C5,stroke:#C2185B,color:#000

    style A2WM fill:#A8DADC,stroke:#457B9D,color:#000
    style A2MEM fill:#D4B8E8,stroke:#7B5BAA,color:#000
    style A2RP fill:#B5EAD7,stroke:#4F9D69,color:#000
    style A2FR fill:#FFB5C5,stroke:#C2185B,color:#000

    style A3WM fill:#A8DADC,stroke:#457B9D,color:#000
    style A3MEM fill:#D4B8E8,stroke:#7B5BAA,color:#000
    style A3RP fill:#B5EAD7,stroke:#4F9D69,color:#000
    style A3FR fill:#FFB5C5,stroke:#C2185B,color:#000
```

**Legend:**
- 🟢 **Monitor** — passive observer; reads the Blackboard state every 5 seconds, makes no decisions.
- 🟠 **OrderGenerator** — adds new orders during runtime to test reactivity.
- 🟡 **Blackboard** — the central shared space; the only channel through which agents exchange information.
- 🔵 🟣 🟪 **Driver Agents** (Oleksiy, Maria, Ivan) — three parallel threads. Each agent has its own private copy of: WorldModel, Memory, RoutePlanner, and Frame.

## Requirements

- **Python 3.10 or higher**
- **No external dependencies.** The project uses only the Python standard library:
  - `random` — randomized order generation
  - `threading` — running each agent as a separate thread
  - `time` — simulation timing
  - `math` — distance calculations
  - `typing` — type hints
  - `dataclasses` — agent frames and order data
  - `enum` — agent status states

The system was developed and tested in the Visual Studio Code terminal. To run it, simply execute the script with Python — no `pip install` step is needed.

## Goal

To develop a multi-agent system in which multiple autonomous driver agents cooperatively perform the task of delivering orders from a warehouse between cities, coordinating through a shared information space without a central dispatcher.

## 1. System Overview

The system models a logistics task: there is a warehouse, three driver agents, and a set of orders for delivering goods between Ukrainian cities. Agents run in parallel as separate threads. Each one decides on its own which orders to take, in what order to fulfill them, and how to optimize the route. Nobody assigns work to them — agents pick up orders from the Blackboard themselves and report completion themselves.

The shared goal is to deliver all orders. When the last delivery is complete, the Blackboard publishes a `GOAL_REACHED` event, and every agent receives a `FINISH` signal.

## 2. System Configuration

Global parameters define the simulation: number of drivers (3), initial number of orders (10), travel speed, agent tick interval, overload limit, zone buffer between agent targets, simulation timeout, schedule of dynamic orders, and the time-to-live of an agent's WorldModel. Two arrays are used as the data domain: a list of Ukrainian cities and a list of product types. All three drivers — Oleksiy, Maria, and Ivan — start from the warehouse located at coordinates (50.0, 50.0). Order positions and priorities are generated randomly with a fixed seed for reproducibility.

## 3. Agent Frame Structure

Every agent has a frame-based structure. A frame is the agent's public card on the Blackboard — a set of slots updated before each action. Frames let the Monitor and other agents see at any moment what each participant is currently doing. Slots include: ID, current goal (oBG), active condition (CON), current action (ACT), and status (STA: IDLE / ACTIVE / BLOCKED / DONE).

## 4. Autonomous Agent Components

A driver agent is not just a command executor — it is autonomous, with its own map of orders, its own memory, and its own route planner. These three components let the agent operate independently even if the Blackboard is temporarily unavailable.

- **WorldModel** — the agent's local copy of order state. Updated incrementally through events or fully via synchronization with the Blackboard (when its TTL expires). A `confidence` value reflects how much the agent trusts its own knowledge.
- **Memory** — accumulated experience: conflict zones, real measurements of speed, traveled routes. It influences future planning and is a simple form of adaptive behavior.
- **RoutePlanner** — TSP nearest-neighbor optimization that determines the order in which queued deliveries are visited.

## 5. Blackboard — Shared Information Space

The Blackboard is the central object of the system through which agents interact. They do not communicate with each other directly: every agent only reads events from the Blackboard and writes its state and frame back to it. This is the classic Blackboard architecture in multi-agent systems.

The Blackboard stores: all orders with their statuses (IDLE → ACTIVE / BLOCKED → DONE), driver states (position, queue, mileage), frames of all agents, exchange proposals between agents, the event log, and counters for the shared goal.

## 6. Agent Initialization and Main Cycle

In `main()`, the Blackboard is created and seeded with initial orders. Three driver agents are then created — each receives a reference to the Blackboard and a shared `stop_event` for shutdown. Once started, each agent runs its own loop: read events, update WorldModel, plan a route, claim an order, execute the delivery, update Memory, publish an updated frame.

## 7. Monitor — System Observation

The Monitor is a separate thread that is not an agent: it makes no decisions and does not affect the Blackboard. Its role is to print a full snapshot of the system every 5 seconds — order statistics, driver queue states, the full table of frames, and the current Memory of each agent.

## 8. Dynamic Orders

The system supports adding new orders during runtime. At a defined moment of the simulation (8 seconds in), `OrderGenerator` posts new orders to the Blackboard. Agents receive an `ORDER_ADDED` event, immediately update their WorldModel, and set the `_plan_dirty = True` flag — meaning they rebuild their routes taking the new orders into account.

## 9. Shutdown — Receiving GOAL_REACHED

When the last order is completed, the Blackboard publishes `GOAL_REACHED`. Every agent reads this event in its event loop and switches to the `DONE` state. The main thread detects `bb.goal_reached == True`, sets the stop event, and all threads stop cleanly.

## Conclusions

The project implements a multi-agent system with a Blackboard architecture in which each agent is an independent thread with its own loop. Agents are both **reactive** — they respond to Blackboard events (`ORDER_ADDED`, `ORDER_TAKEN`, `GOAL_REACHED`) and adapt to changes in the environment — and **proactive** — they plan routes through several cities ahead, claim full plans at once, and publish their planned positions.

Load balancing is implemented through a propose/accept mechanism for order exchange, without any central dispatcher, providing decentralized coordination. Agent memory adjusts speed estimates based on real measurements and remembers conflict zones, which influences future planning and represents a simple form of adaptive behavior.

The system demonstrates the same architectural principles that underlie logistics platforms such as Uber, Amazon Warehouse Robots, and task-management systems like Jira. The key difference from production systems is the simulated environment (delays instead of real GPS, threads instead of full processes), which can serve as a prototype for a real multi-agent system.
