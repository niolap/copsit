-- Create the table
CREATE TABLE text_data (
    text_col VARCHAR2(50)
);

-- PL/SQL block to insert 100 rows every second
DECLARE
    v_counter NUMBER := 0;
    v_batch_size NUMBER := 10000;
    v_total_iterations NUMBER := 10000; -- Change this to control how many seconds to run
BEGIN
    FOR i IN 1..v_total_iterations LOOP
        -- Insert 100 rows
        FOR j IN 1..v_batch_size LOOP
            v_counter := v_counter + 1;
            INSERT INTO text_data (text_col) 
            VALUES ('Text entry ' || v_counter);
        END LOOP;
        
        COMMIT;
        
        -- Display progress
        DBMS_OUTPUT.PUT_LINE('Inserted batch ' || i || ' (' || (i * v_batch_size) || ' total rows)');
        
        -- Wait 1 second before next batch (except on last iteration)
        IF i < v_total_iterations THEN
            DBMS_LOCK.SLEEP(1);
        END IF;
    END LOOP;
    
    DBMS_OUTPUT.PUT_LINE('Complete! Total rows inserted: ' || v_counter);
END;
/

-- Query to verify the data
SELECT COUNT(*) FROM text_data;
SELECT * FROM text_data WHERE ROWNUM <= 10;
