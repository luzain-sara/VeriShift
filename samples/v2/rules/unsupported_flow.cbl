      >>SOURCE FORMAT FREE
*> Development fixture: every construct here must be reported, never silently interpreted.
IDENTIFICATION DIVISION.
PROGRAM-ID. UNSUPPORTED-FLOW.

DATA DIVISION.
WORKING-STORAGE SECTION.
01 WS-A               PIC 9(3).
01 WS-B               PIC 9(3).
01 WS-TABLE.
   05 WS-SLOT         PIC 9(3) OCCURS 5 TIMES.

PROCEDURE DIVISION.
MAIN-PARA.
    ACCEPT WS-A
    IF WS-A > 10 AND < 20
        DISPLAY "BAND"
    END-IF
    IF WS-SLOT(1) = 0
        DISPLAY "EMPTY"
    END-IF
    COMPUTE WS-B = WS-A * 2
        ON SIZE ERROR DISPLAY "TOO BIG"
    END-COMPUTE
    IF WS-B > 100
        GO TO LAST-PARA
    END-IF
    DISPLAY "FIRST".
LAST-PARA.
    STOP RUN.
