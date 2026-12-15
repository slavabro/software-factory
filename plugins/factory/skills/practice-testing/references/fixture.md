# Testing fixture

Fixture for the testing practice: the reviewer must report the first snippet and stay silent on the second.

## Breaks `testing.deterministic` and `testing.real-subject`

Expected finding: `[major] testing.deterministic` for the real clock and the sleep, and `[major] testing.real-subject` for the patched subject.

```python
def test_invoice_is_overdue(monkeypatch):
    invoice = Invoice(due=datetime.now() + timedelta(seconds=1))
    monkeypatch.setattr(Invoice, "is_overdue", lambda self: True)
    time.sleep(2)
    assert invoice.is_overdue()
```

## Fine

```python
def test_invoice_is_overdue_one_second_after_due():
    clock = FixedClock("2026-03-31T23:59:59Z")
    invoice = make_invoice(due="2026-03-31T23:59:58Z")  # factory: every other field defaulted
    assert invoice.is_overdue(clock)
    assert not make_invoice(due="2026-04-01T00:00:00Z").is_overdue(clock)
```
