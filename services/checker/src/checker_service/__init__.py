"""Checker service: the scheduler. Vets new sites, checks every site on a fixed schedule and records alerts.

The only service that contacts monitored (untrusted) sites. It has no access to user accounts, sessions or
e-mail addresses, and holds no mail key: a compromise here exposes monitoring data, nothing about identity."""
