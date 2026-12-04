-- 003-destination: where an outbound parcel is going: city and state only, never a street address.

ALTER TABLE shipment ADD COLUMN destination_city TEXT;
ALTER TABLE shipment ADD COLUMN destination_state TEXT;
