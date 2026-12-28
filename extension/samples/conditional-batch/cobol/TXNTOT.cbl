      * SAMPLE program.
       IDENTIFICATION DIVISION.
       PROGRAM-ID. TXNTOT.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT TXNS ASSIGN TO TXNIN
               ORGANIZATION IS LINE SEQUENTIAL.
           SELECT TOTALS ASSIGN TO TOTOUT
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD TXNS.
       01 TXNS-LINE PIC X(12).
       FD TOTALS.
       01 TOTALS-LINE PIC X(9).
       WORKING-STORAGE SECTION.
           COPY TXNREC.
       01 END-FLAG       PIC X VALUE "N".
       01 AMOUNT         PIC 9(7).
       01 TOTAL          PIC 9(9) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN INPUT TXNS.
           PERFORM UNTIL END-FLAG = "Y"
               READ TXNS INTO TXN-RECORD
                   AT END MOVE "Y" TO END-FLAG
                   NOT AT END
                       MOVE TXN-AMOUNT TO AMOUNT
                       ADD AMOUNT TO TOTAL
               END-READ
           END-PERFORM.
           CLOSE TXNS.
           OPEN OUTPUT TOTALS.
           WRITE TOTALS-LINE FROM TOTAL.
           CLOSE TOTALS.
           DISPLAY "TOTAL WRITTEN".
           STOP RUN.
