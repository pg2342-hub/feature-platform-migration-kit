-- type: online
-- resolves: user
-- source: customer_warehouse
-- Tecton view user_home_location; Tecton read s3://tecton.ai.public/tutorials/fraud_demo/customers/
SELECT
    user_id AS id,
    lat AS user_home_location__lat,
    long AS user_home_location__long
FROM fraud_users
