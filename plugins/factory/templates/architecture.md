# Architecture

How the system is built, for an engineer who joins tomorrow: its parts, how they talk, where data lives, and the rules
that keep it that way. Describe what is, not what is planned.

## Purpose and scope

What the system does, for whom, and what it deliberately does not do.

## Parts

Each component (service, package, process): its job, its owner, where its code lives.

## How they talk

The calls, events and queues between the parts, and what each carries. A diagram helps.

## Data

Where data is stored, who writes it, who reads it, and how it is backed up or rebuilt.

## Running it

How it is deployed and configured, and what it depends on outside itself.

## Rules

The invariants every change must keep (boundaries, ownership, security), and how they are checked.

## Known limits (optional)

Where it bends: scale, single points of failure, debt the team has accepted.
