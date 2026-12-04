"""Notifier service: the only service that holds the mail key and delivers e-mail.

It sends queued alerts (the transactional outbox) and sign-in links. E-mail addresses are looked up from the
identity service at send time and never stored here."""
