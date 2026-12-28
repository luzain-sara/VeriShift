      * SAMPLE program.
       IDENTIFICATION DIVISION.
       PROGRAM-ID. TXNVAL.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT TXNS ASSIGN TO TXNIN
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD TXNS.
       01 TXNS-LINE PIC X(12).
       WORKING-STORAGE SECTION.
           COPY TXNREC.
       01 END-FLAG       PIC X VALUE "N".
       01 BAD-COUNT      PIC 9(3) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN INPUT TXNS.
           PERFORM UNTIL END-FLAG = "Y"
               READ TXNS INTO TXN-RECORD
                   AT END MOVE "Y" TO END-FLAG
                   NOT AT END
                       IF TXN-AMOUNT IS NOT NUMERIC
                           ADD 1 TO BAD-COUNT
                           DISPLAY "REJECTED " TXN-ID
                       END-IF
               END-READ
           END-PERFORM.
           CLOSE TXNS.
           DISPLAY "BAD RECORDS " BAD-COUNT.
           IF BAD-COUNT > 0
               MOVE 8 TO RETURN-CODE
           END-IF.
           STOP RUN.
