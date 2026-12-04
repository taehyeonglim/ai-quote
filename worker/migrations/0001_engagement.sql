CREATE TABLE card_hearts (
    slug TEXT NOT NULL,
    visitor_hash TEXT NOT NULL CHECK(length(visitor_hash) = 64),
    PRIMARY KEY (slug, visitor_hash)
) WITHOUT ROWID;
CREATE TABLE card_totals (
    slug TEXT PRIMARY KEY,
    amount INTEGER NOT NULL CHECK(amount >= 0)
) WITHOUT ROWID;
CREATE TRIGGER heart_added AFTER INSERT ON card_hearts BEGIN
    INSERT INTO card_totals(slug, amount) VALUES(NEW.slug, 1)
      ON CONFLICT(slug) DO UPDATE SET amount = amount + 1;
END;
CREATE TRIGGER heart_removed AFTER DELETE ON card_hearts BEGIN
    UPDATE card_totals SET amount = amount - 1 WHERE slug = OLD.slug;
END;

CREATE TABLE visit_browsers (
    day TEXT NOT NULL,
    visitor_hash TEXT NOT NULL CHECK(length(visitor_hash) = 64),
    PRIMARY KEY (day, visitor_hash)
) WITHOUT ROWID;
CREATE TABLE visit_days (
    day TEXT PRIMARY KEY,
    amount INTEGER NOT NULL CHECK(amount >= 0)
) WITHOUT ROWID;
CREATE TABLE visit_total (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    amount INTEGER NOT NULL CHECK(amount >= 0)
);
INSERT INTO visit_total VALUES (1, 0);
CREATE TRIGGER visitor_added AFTER INSERT ON visit_browsers BEGIN
    INSERT INTO visit_days(day, amount) VALUES(NEW.day, 1)
      ON CONFLICT(day) DO UPDATE SET amount = amount + 1;
    UPDATE visit_total SET amount = amount + 1 WHERE singleton = 1;
END;
