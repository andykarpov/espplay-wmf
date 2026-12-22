;; Modules (XM, XMZ, S3M, MOD) on the tracker of the ESP firmware (ZiFi32 of
;; Alex Korochinskiy, as his XMPLAY.WMF): the plugin sends the file, the ESP
;; builds the module and plays it; the plugin shows its position and stops it.
;;
;; An overlay: assembled for ovl_start (the place of id3.asm and mpeg.asm,
;; which a module does not need), kept in page 1 of the plugin and copied
;; there by ovl_tk (main.asm) before a module, the MP3 code put back by
;; ovl_mp3 before the next file. So it runs in page 0 and calls WC as the
;; rest of the plugin does. Its variables are part of it: set up again at
;; every copy.
;;
;; The firmware (2026.12.08 and later): XM / MOD by the stream loaders
;; (0xAB / 0xAC: the ESP asks part after part, DATA_OFFSET and DATA_SIZE, and
;; builds the module while it reads; READY with the handle after the last
;; part, after the length of the song is measured, up to 8 s). From
;; 2026.12.15 XMZ (4 bytes of the unpacked size, then zlib) and S3M go so too,
;; without a copy of the whole module in the memory of the ESP: 0xAE keeps the
;; packed file and unpacks it into the XM parser after the last part; 0xAD
;; follows the parapointers, so the ESP says the offset of every part (back
;; too), cuts the size at the end of the file and tells the end by DATA_OFFSET
;; = #FFFFFFFF. In 2026.12.08 there is no 0xAE, and 0xAD aborts at the end of
;; the file and then hangs: tk_load asks first (0xAE of 0 bytes: refused by
;; its size, or not known), and there both go as an object: MAKE_OBJECT,
;; WRITE_OBJECT, (UNZIP), TRACK_INIT.
;; Object handles start at 0 (find_avail_handle): tk_on, not the handle,
;; says that a module plays. Then TRACK_SET_PARAMS (one pass of the
;; song), TRACK_PLAY, TRACK_GET_INFO once a frame; TRACK_STOP / TRACK_PLAY
;; pause it (the player goes on from where it stopped). The tracker has no
;; volume of its own for the host and no seek: the keys of those do nothing.

TK_XM           equ 1
TK_XMZ          equ 2
TK_S3M          equ 3
TK_MOD          equ 4

R_OBJ_TYPE      equ #02
R_HANDLE        equ #0B
R_TINFO         equ #28             ; TRACK_GET_INFO: #28..#39
TINFO_LEN       equ 18
R_MAXLOOP       equ #3A
TI_STATUS       equ 0
TI_PIDX         equ 2               ; position in the order list
TI_PAT          equ 3
TI_ROW          equ 4
TI_SAMPLES      equ 5
TI_BPM          equ 9
TI_TEMPO        equ 11
TI_TOTAL        equ 14

C_T_INIT        equ #A0
C_T_PLAY        equ #A1
C_T_STOP        equ #A2
C_T_PARAMS      equ #A6
C_T_INFO        equ #A8
C_XM_LOAD       equ #AB
C_MOD_LOAD      equ #AC
C_S3M_LOAD      equ #AD
C_XMZ_LOAD      equ #AE
C_BREAK         equ #EF
C_MKOBJ         equ #E0
C_WROBJ         equ #E1
C_KILL          equ #E4
C_UNZIP         equ #F2
OT_XM           equ 5
OT_ZIP          equ 8
OT_S3M          equ 12
TS_STOPPED      equ #20
E_ERR_STATE     equ #82             ; ESP_ERR_INV_STATE
E_ERR_SIZE      equ #84             ; ESP_ERR_INV_SIZE
E_ERR_READ      equ #FF             ; ours: the card did not give the file

TK_CHUNK        equ BUFSZ
LONG_WAITS      equ 20              ; esp_waits of ~1 s: a module unpacked, then measured (8 s)
TK_RATE         equ 44100           ; samples a second of the tracker
E_ERR_NOMEM     equ #99             ; ESP_ERR_OUT_OF_MEMORY: the module is too big

X_TK_LOAD       equ 7               ; the Load bar (Buf of the stream is at 6)

;; From play_file (main.asm), the window placed: A = TK_* of the file
tk_play:
    ld (tk_type),a
    xor a
    ld (tk_handle),a
    ld (tk_on),a
    ld (tk_info + TI_STATUS),a
    call tk_head
    WCALL WCF_GEDPL
    call ui_frame
    ld hl,tk_labels
    call ui_labels
    call tk_static
    ld hl,s_tk_load
    call tk_status
    call keys_up                ; the ENTER that started us must be released
    call tk_load
    jr c,tk_fail
    call tk_start
    jr c,tk_fail
    ld a,1
    ld (tk_on),a                ; handle 0 is a valid object
    ld hl,s_empty
    call tk_status
    call vis_start
    ld hl,(WC_TMN)
    ld (last_tmn),hl
tk_loop:
    ei
    ld a,(exit_req)
    or a
    jr nz,tk_exit
    ld hl,(WC_TMN)
    ld de,(last_tmn)
    or a
    sbc hl,de
    jr z,tk_loop
    add hl,de
    ld (last_tmn),hl
    call tk_keys
    call tk_tick
    jr tk_loop

;; Stop the module, free the memory of the ESP, then as every file
tk_exit:
    ld a,C_T_STOP
    call esp_run
    ld a,C_KILL
    call esp_run
    jp do_exit

;; The ESP refused the module (A = its status): said in the window for
;; ERR_FRAMES (Esc at once), then the next file
tk_fail:
    ld (tk_err),a
    ld hl,s_tk_nomem
    cp E_ERR_NOMEM
    jr z,.show
    ld de,tbuf
    ld hl,s_tk_err
    call sapp
    ld a,(tk_err)
    call hex8
    xor a
    ld (de),a
    ld hl,tbuf
.show:
    call tk_status
    ld b,ERR_FRAMES
.wait:
    push bc
    ld de,(WC_TMN)
.frame:
    ei
    ld hl,(WC_TMN)
    or a
    sbc hl,de
    jr z,.frame
    call key_esc
    pop bc
    jr nz,.esc
    djnz .wait
    ld a,EXIT_NEXT
    jr .set
.esc:
    ld a,EXIT_ESC
.set:
    ld (exit_req),a
    jp tk_exit

;; ---------------------------------------------------------------------------
;; Loading

;; A = command -> A = status; CF = 1 not done in LONG_WAITS esp_waits
tk_run_long:
    call esp_cmd
    ld b,LONG_WAITS
.w:
    push bc
    ld c,0
    call esp_wait
    pop bc
    ret nc
    djnz .w
    scf
    ret

;; E = handle register value
tk_set_handle:
    ld a,(tk_handle)
    ld e,a
    ld d,R_HANDLE
    jp esp_wr8

;; OUT: CF = 0 the module is ready (tk_handle); CF = 1 A = the status
tk_load:
    ld a,C_T_STOP               ; a module before (Space of XMPLAY leaves one playing)
    call esp_run
    ld a,C_KILL
    call esp_run
    ld hl,0
    ld (tk_pos),hl
    ld (tk_pos+2),hl
    ld a,(tk_type)
    ld c,C_XM_LOAD
    cp TK_XM
    jr z,.cmd
    ld c,C_MOD_LOAD
    cp TK_MOD
    jr z,.cmd
    ; XMZ, S3M: 0xAE of 0 bytes changes nothing: a bad size where it is there;
    ; any other answer is a firmware whose 0xAD can not be used either
    ld hl,tk_zero
    ld d,E_REG_SIZE
    call esp_wr32
    ld a,C_XMZ_LOAD
    call esp_run
    cp E_ERR_SIZE
    jp nz,tk_load_obj
    ld a,(tk_type)
    cp TK_S3M
    jp z,tk_load_s3m
    ld c,C_XMZ_LOAD
.cmd:
    ld a,c
    ld (tk_cmd),a
.part:
    call tk_left                ; HL = bytes of this part
    jr z,.done
    ld (tk_n),hl
    inc hl : inc hl : inc hl    ; DATA_SIZE: a multiple of 4
    ld a,l : and #FC : ld l,a
    ld (esp_tmp4),hl
    ld hl,0
    ld (esp_tmp4+2),hl
    ld d,E_REG_SIZE
    ld hl,esp_tmp4
    call esp_wr32
    ; DATA_OFFSET: the file size with the first part, then 0
    ld hl,(tk_pos)
    ld a,h : or l
    ld hl,(tk_pos+2)
    or h : or l
    ld hl,file_size
    jr z,.off
    ld hl,tk_zero
.off:
    ld d,E_REG_OFFSET
    call esp_wr32
    ld a,(tk_cmd)
    call esp_cmd
    call esp_m2s
    jr c,.fail
    cp E_ST_M2S
    jr nz,.fail
    ; the part the ESP asks for must be the next one
    ld d,E_REG_OFFSET
    ld hl,tk_tmp
    ld b,4
    call esp_rd
    ld hl,tk_tmp
    ld de,tk_pos
    ld b,4
.cmp:
    ld a,(de)
    cp (hl)
    ld a,E_ERR_STATE
    jr nz,.fail
    inc hl
    inc de
    djnz .cmp
    call tk_send
    jr c,.fail
    jr .part
.done:
    ld d,R_HANDLE
    call esp_rd8
    ld (tk_handle),a
    or a
    ret
.fail:
    ld (tk_err),a
    ld a,C_BREAK                ; the module half built: freed
    call esp_run
    ld a,(tk_err)
    scf
    ret

;; S3M: the ESP says which part it wants (tk_pos, any order), the last one is
;; followed by DATA_OFFSET = #FFFFFFFF. OUT: as tk_load
tk_load_s3m:
    ld hl,file_size             ; DATA_OFFSET: the file size, then 0
.part:
    ld d,E_REG_OFFSET
    call esp_wr32
    ld hl,tk_chunk
    ld d,E_REG_SIZE             ; the ESP cuts it at the end of the file
    call esp_wr32
    ld a,C_S3M_LOAD
    call esp_cmd
    call esp_m2s
    jr c,.fail
    cp E_ST_M2S
    jr nz,.fail
    ld d,E_REG_OFFSET
    ld hl,tk_pos
    ld b,4
    call esp_rd
    call tk_left                ; the same cut here
    ld a,E_ERR_STATE
    jr z,.fail
    ld (tk_n),hl
    call tk_send
    jr c,.fail
    ld d,E_REG_OFFSET
    ld hl,tk_tmp
    ld b,4
    call esp_rd
    ld hl,(tk_tmp)
    ld de,(tk_tmp+2)
    ld a,h : and l : and d : and e
    inc a
    ld hl,tk_zero
    jr nz,.part
    ld hl,(file_size) : ld (tk_pos),hl      ; the last part need not be the
    ld hl,(file_size+2) : ld (tk_pos+2),hl  ; end of the file: the bar full
    call tk_loadbar
    jp tk_load.done
.fail:
    jp tk_load.fail

;; OUT: HL = min(file_size - tk_pos, TK_CHUNK); Z when nothing is left
tk_left:
    ld hl,(file_size) : ld bc,(tk_pos) : or a : sbc hl,bc : ex de,hl
    ld hl,(file_size+2) : ld bc,(tk_pos+2) : sbc hl,bc
    jr c,.none
    ld a,h : or l
    jr nz,.full
    ld hl,TK_CHUNK
    ex de,hl                    ; HL = left (< 64 KB), DE = TK_CHUNK
    or a
    sbc hl,de
    add hl,de
    jr c,.some
.full:
    ld hl,TK_CHUNK
.some:
    ld a,h : or l
    ret
.none:
    xor a
    ld h,a
    ld l,a
    ret

;; The part at tk_pos (tk_n bytes) to the ESP that took the command with
;; M2S; tk_pos += tk_n, the Load bar. OUT: CF = 1 A = status
tk_send:
    ld hl,(tk_pos) : ld (file_pos),hl
    ld hl,(tk_pos+2) : ld (file_pos+2),hl
    call rd_refill
    ld a,E_ERR_READ
    scf
    ret z
    ld hl,(tk_n)
    ld (esp_tmp4),hl            ; esp_xfer pads tk_n to the DATA_SIZE sent
    ld a,LONG_WAITS
    ld (esp_long),a
    ld hl,BUF
    ld de,(tk_n)
    ld a,WEND_TRIES
    call esp_xfer
    ld a,0
    ld (esp_long),a
    jr nc,.sent
    ld d,E_REG_STATUS
    call esp_rd8
    scf
    ret
.sent:
    ld hl,(tk_pos) : ld bc,(tk_n) : add hl,bc : ld (tk_pos),hl
    jr nc,.bar
    ld hl,(tk_pos+2) : inc hl : ld (tk_pos+2),hl
.bar:
    call tk_loadbar
    or a
    ret

;; XMZ, S3M on the firmware of 2026.12.08: the file as an object of the ESP
;; (XMZ unpacked there), then TRACK_INIT makes the module of it
tk_load_obj:
    ld d,E_REG_SIZE
    ld hl,file_size
    call esp_wr32
    ld e,OT_ZIP
    ld a,(tk_type)
    cp TK_XMZ
    jr z,.type
    ld e,OT_S3M
.type:
    ld d,R_OBJ_TYPE
    call esp_wr8
    ld a,C_MKOBJ
    call esp_run
    jr c,.fail
    cp E_ST_READY
    jr nz,.fail
    ld d,R_HANDLE
    call esp_rd8
    ld (tk_handle),a
.part:
    call tk_left
    jr z,.unzip
    ld (tk_n),hl
    ld (esp_tmp4),hl
    ld hl,0
    ld (esp_tmp4+2),hl
    call tk_set_handle
    ld d,E_REG_SIZE
    ld hl,esp_tmp4
    call esp_wr32
    ld d,E_REG_OFFSET
    ld hl,tk_pos
    call esp_wr32
    ld a,C_WROBJ
    call esp_cmd
    call esp_m2s
    jr c,.fail
    cp E_ST_M2S
    jr nz,.fail
    call tk_send
    jr c,.fail
    jr .part
.unzip:
    ld a,(tk_type)
    cp TK_XMZ
    jr nz,.init
    call tk_set_handle
    ld de,R_OBJ_TYPE*256 + OT_XM
    call esp_wr8
    ld d,E_REG_SIZE
    ld hl,file_size
    call esp_wr32
    ld a,C_UNZIP
    call tk_run_long
    jr c,.fail
    cp E_ST_READY
    jr nz,.fail
.init:
    call tk_set_handle
    ld a,C_T_INIT
    call tk_run_long
    jr c,.fail
    cp E_ST_READY
    jr nz,.fail
    or a
    ret
.fail:
    scf
    ret

;; One pass of the song, then play. OUT: CF = 1 A = status
tk_start:
    call tk_set_handle
    ld de,R_MAXLOOP*256 + 1
    call esp_wr8
    ld a,C_T_PARAMS
    call esp_run
    jr c,.fail
    cp E_ST_READY
    jr nz,.fail
    call tk_set_handle
    ld a,C_T_PLAY
    call esp_run
    jr c,.fail
    cp E_ST_READY
    jr nz,.fail
    or a
    ret
.fail:
    scf
    ret

;; ---------------------------------------------------------------------------
;; Playing

tk_keys:
    call key_esc   : jr nz,.esc
    call key_space : jr nz,.next
    call key_enter : jr nz,.next
    call key_bspc  : jr nz,.prev
    call key_char
    ret z
    cp 'p' : jr z,.prev
    cp 's' : jr z,tk_pause
    cp 'a' : jp z,vis_toggle
    ret
.esc:
    ld a,EXIT_ESC
    jr .set
.next:
    ld a,EXIT_NEXT
    jr .set
.prev:
    ld a,EXIT_PREV
.set:
    ld (exit_req),a
    ret

tk_pause:
    ld a,(paused)
    xor 1
    ld (paused),a
    ld a,C_T_STOP
    jr nz,.cmd
    call tk_set_handle
    ld a,C_T_PLAY
.cmd:
    call esp_run
    call tk_stline
    jp tk_prog

;; Once a frame: the analyzer, the state of the module; the end of the song
tk_tick:
    call vis_frame
    call tk_set_handle
    ld a,C_T_INFO
    call esp_run
    jr c,.ui
    cp E_ST_READY
    jr nz,.ui
    ld d,R_TINFO
    ld hl,tk_info
    ld b,TINFO_LEN
    call esp_rd
    ld a,(paused)
    or a
    jr nz,.ui
    ld a,(tk_info + TI_STATUS)
    cp TS_STOPPED               ; the pass is over
    jr nz,.ui
    ld a,1
    ld (eof),a
    ld a,EXIT_END
    ld (exit_req),a
    call tk_prog
.ui:
    ld hl,fcnt
    inc (hl)
    ld a,(hl)
    cp 5
    ret c
    ld (hl),0
    call tk_line
    jp tk_prog

;; ---------------------------------------------------------------------------
;; The window

tk_labels:
    db Y_FILE,   2 : dw s_l_file
    db Y_TITLE,  2 : dw s_l_title
    db Y_ARTIST, 2 : dw s_l_trk
    db Y_ALBUM,  2 : dw s_l_chn
    db Y_ALBUM, 18 : dw s_l_ins
    db Y_ALBUM, 37 : dw s_l_pat
    db Y_DEC,    2 : dw s_l_dec
    db Y_BUF,    2 : dw s_l_load
    db #FF

;; What does not change: the file, the header, the keys
tk_static:
    ld hl,fname
    ld de,Y_FILE*256 + X_VAL
    ld c,W_VAL
    ld a,CLR_VALUE
    call prn_fld
    ld hl,tk_name
    ld de,Y_TITLE*256 + X_VAL
    ld c,W_VAL
    ld a,CLR_VALUE
    call prn_fld
    ld hl,tk_trk
    ld de,Y_ARTIST*256 + X_VAL + 1
    ld c,W_VAL - 1
    ld a,CLR_VALUE
    call prn_fld
    ld hl,(tk_chn)
    ld de,Y_ALBUM*256 + 12
    call tk_num
    ld hl,(tk_ins)
    ld de,Y_ALBUM*256 + 31
    call tk_num
    ld hl,(tk_pat)
    ld de,Y_ALBUM*256 + 47
    call tk_num
    ld hl,s_esp
    ld de,Y_DEC*256 + 11
    ld c,7
    ld a,CLR_VALUE
    call prn_fld
    ld hl,s_tk_keys
    ld de,Y_KEYS*256 + 1
    ld a,CLR_KEYS
    call prn_z
    call ui_list
    ld a,0
    call tk_lbar
    call tk_line
    jp tk_prog

;; HL = a number (#FFFF: not known, "-") at D, E, 5 wide
tk_num:
    push de
    ld de,tbuf
    ld a,h : and l
    inc a
    jr nz,.n
    ld a,'-'
    ld (de),a
    inc de
    jr .z
.n:
    call utoa16
.z:
    xor a
    ld (de),a
    pop de
    ld hl,tbuf
    ld c,5
    ld a,CLR_VALUE
    jp prn_fld

;; HL = 0-terminated text on the status line
tk_status:
    ld de,Y_STAT*256 + X_STAT
    ld c,W_STAT
    ld a,CLR_VALUE
    jp prn_fld

;; The status line from the state: Paused, End of track or nothing
tk_stline:
    ld hl,s_empty
    ld a,(eof)
    or a
    jr z,.p
    ld hl,s_end
.p:
    ld a,(paused)
    or a
    jr z,tk_status
    ld hl,s_paused
    jr tk_status

;; "XM module   Pos 12/42   Pattern 17   Row 34   BPM 125/6"
tk_line:
    ld de,fmtbuf
    ld a,(tk_type)
    ld hl,s_tk_xm
    cp TK_XM
    jr z,.t
    ld hl,s_tk_xmz
    cp TK_XMZ
    jr z,.t
    ld hl,s_tk_s3m
    cp TK_S3M
    jr z,.t
    ld hl,s_tk_mod
.t:
    call sapp
    ld a,(tk_on)
    or a
    jr z,.end                   ; not playing yet
    ld hl,s_tk_pos
    call sapp
    ld a,(tk_info + TI_PIDX)
    call .dec
    ld hl,(tk_len)
    ld a,h : and l
    inc a
    jr z,.pat
    ld a,'/'
    ld (de),a
    inc de
    call utoa16
.pat:
    ld hl,s_tk_pat
    call sapp
    ld a,(tk_info + TI_PAT)
    call .dec
    ld hl,s_tk_row
    call sapp
    ld a,(tk_info + TI_ROW)
    call .dec
    ld hl,s_tk_bpm
    call sapp
    ld hl,(tk_info + TI_BPM)
    call utoa16
    ld a,'/'
    ld (de),a
    inc de
    ld hl,(tk_info + TI_TEMPO)
    call utoa16
.end:
    xor a
    ld (de),a
    ld hl,fmtbuf
    ld de,Y_FMT*256 + 2
    ld c,WIN_W - 3
    ld a,CLR_VALUE
    jp prn_fld
.dec:
    ld l,a
    ld h,0
    jp utoa16

;; Icon, elapsed time, the bar, the length of the song
tk_prog:
    ld b,ICON_PLAY
    ld a,(paused)
    or a
    jr z,.np
    ld b,ICON_PAUSE
.np:
    ld a,(eof)
    or a
    jr z,.ne
    ld b,ICON_END
.ne:
    ld a,b
    ld (tbuf),a
    ld hl,tbuf
    ld de,Y_PROG*256 + 2
    ld bc,1
    ld a,CLR_TIME
    call prn
    ld hl,tk_info + TI_SAMPLES
    call tk_secs
    ld (tk_el),hl
    ld de,tbuf
    call fmt_time
    ld hl,tbuf
    ld de,Y_PROG*256 + 4
    ld bc,5
    ld a,CLR_TIME
    call prn
    ld hl,tk_info + TI_TOTAL
    call tk_secs
    ld (tk_tot),hl
    ld a,h : or l
    jr nz,.tt
    ld hl,#FFFF                 ; not measured
.tt:
    ld de,tbuf
    call fmt_time
    ld hl,tbuf
    ld de,Y_PROG*256 + X_TOTAL
    ld bc,5
    ld a,CLR_TIME
    call prn
    ; bar = elapsed * W_BAR / total
    xor a
    ld hl,(tk_tot)
    ld b,h
    ld c,l
    ld a,h : or l
    jr z,.bar
    ld hl,(tk_el)
    ld (m32),hl
    ld hl,0
    ld (m32+2),hl
    push bc
    ld bc,W_BAR
    call mul32_16
    call st_dvd
    pop bc
    call div32_16
    ld a,(dvd)
    cp W_BAR
    jr c,.bar
    ld a,W_BAR
.bar:
    ld de,Y_PROG*256 + X_BAR
    ld c,W_BAR
    jp prn_bar

;; HL = 4 bytes of samples -> HL = seconds (at most #FFFE)
tk_secs:
    ld de,dvd
    ld bc,4
    ldir
    ld bc,TK_RATE
    call div32_16
    ld hl,(dvd+2)
    ld a,h : or l
    ld hl,(dvd)
    jr nz,.big
    ld a,h : and l
    inc a
    ret nz
.big:
    ld hl,#FFFE
    ret

;; The Load bar from tk_pos / file_size
tk_loadbar:
    ld hl,(tk_pos) : ld (m32),hl
    ld hl,(tk_pos+2) : ld (m32+2),hl
    ld hl,(file_size)
    ld de,(file_size+2)
.norm:
    ld a,d : or e
    jr z,.normd
    srl d : rr e : rr h : rr l
    ld a,(m32+3) : srl a : ld (m32+3),a
    ld a,(m32+2) : rra : ld (m32+2),a
    ld a,(m32+1) : rra : ld (m32+1),a
    ld a,(m32) : rra : ld (m32),a
    jr .norm
.normd:
    ld a,h : or l
    ld a,100
    jr z,tk_lbar
    push hl
    ld bc,100
    call mul32_16
    call st_dvd
    pop bc
    call div32_16
    ld a,(dvd)
    cp 101
    jr c,tk_lbar
    ld a,100
;; A = percent: 8 cells and the number
tk_lbar:
    ld (tmpb),a
    ld c,12
    ld l,a
    ld h,0
    call div16_8                ; 100 % = 8 cells
    ld a,l
    ld de,Y_BUF*256 + X_TK_LOAD
    ld c,8
    call prn_bar
    ld a,(tmpb)
    ld l,a
    ld h,0
    ld de,tbuf
    call utoa16
    ld a,'%'
    ld (de),a
    inc de
    xor a
    ld (de),a
    ld hl,tbuf
    ld de,Y_BUF*256 + X_TK_LOAD + 9
    ld c,4
    ld a,CLR_VALUE
    jp prn_fld

;; ---------------------------------------------------------------------------
;; The header of the file (the first part of it in BUF): name, tracker,
;; channels, instruments, patterns, length of the order list. XMZ is packed:
;; none of them.
tk_head:
    ld hl,#FFFF
    ld (tk_chn),hl
    ld (tk_ins),hl
    ld (tk_pat),hl
    ld (tk_len),hl
    xor a
    ld (tk_name),a
    ld (tk_trk),a
    call rd_init
    call rd_refill
    ret z
    ld a,(tk_type)
    cp TK_XM
    jr z,tk_h_xm
    cp TK_S3M
    jp z,tk_h_s3m
    cp TK_MOD
    jp z,tk_h_mod
    ld hl,s_tk_zip
    ld de,tk_trk
    jp sapp0

;; HL = text in BUF, B = its length -> DE, control characters as spaces,
;; trailing spaces off, 0 at the end
tk_copy:
    push de
.c:
    ld a,(hl)
    cp ' '
    jr nc,.p
    ld a,' '
.p:
    ld (de),a
    inc hl
    inc de
    djnz .c
    xor a
    ld (de),a
    pop hl                      ; HL = the start
.trim:
    dec de
    ld a,e : cp l : jr nz,.t
    ld a,d : cp h : jr nz,.t
    ld a,(de)                   ; the first character
    cp ' '
    ret nz
    xor a
    ld (de),a
    ret
.t:
    ld a,(de)
    cp ' '
    ret nz
    xor a
    ld (de),a
    jr .trim

;; HL = string -> DE with its 0
sapp0:
    call sapp
    xor a
    ld (de),a
    ret

tk_h_xm:
    ld hl,BUF + 17
    ld de,tk_name
    ld b,20
    call tk_copy
    ld hl,BUF + 38
    ld de,tk_trk
    ld b,20
    call tk_copy
    ld hl,(BUF + 64) : ld (tk_len),hl
    ld hl,(BUF + 68) : ld (tk_chn),hl
    ld hl,(BUF + 70) : ld (tk_pat),hl
    ld hl,(BUF + 72) : ld (tk_ins),hl
    ret

tk_h_s3m:
    ld hl,BUF
    ld de,tk_name
    ld b,28
    call tk_copy
    ld hl,(BUF + #20) : ld (tk_len),hl
    ld hl,(BUF + #22) : ld (tk_ins),hl
    ld hl,(BUF + #24) : ld (tk_pat),hl
    ; channels: the settings #40..#5F below 16 are PCM channels in use
    ld hl,BUF + #40
    ld bc,32*256
.ch:
    ld a,(hl)
    cp 16
    jr nc,.nc
    inc c
.nc:
    inc hl
    djnz .ch
    ld l,c
    ld h,0
    ld (tk_chn),hl
    ; the tracker: Cwt/v at #28
    ld de,tk_trk
    ld a,(BUF + #29)
    rrca : rrca : rrca : rrca
    and #0F
    ld hl,s_tk_st3
    dec a
    jr z,.st3
    ld hl,s_tk_imago
    dec a
    jr z,.name
    ld hl,s_tk_it
    dec a
    jr z,.name
    ld hl,s_tk_schism
    dec a
    jr z,.name
    ld hl,s_tk_mpt
    dec a
    jr z,.name
    ld hl,s_tk_s3mf
.name:
    jp sapp0
.st3:
    call sapp                   ; "Scream Tracker x.yy"
    ld a,(BUF + #29)
    and #0F
    add a,'0'
    ld (de),a
    inc de
    ld a,'.'
    ld (de),a
    inc de
    ld a,(BUF + #28)
    push af
    rrca : rrca : rrca : rrca
    call .hex
    pop af
    call .hex
    xor a
    ld (de),a
    ret
.hex:
    and #0F
    add a,'0'
    cp '9' + 1
    jr c,.h
    add a,'A' - '9' - 1
.h:
    ld (de),a
    inc de
    ret

tk_h_mod:
    ld hl,BUF
    ld de,tk_name
    ld b,20
    call tk_copy
    ; a signature at 1080: 31 instruments; without one 15
    ld hl,BUF + 1080
    ld b,4
.sig:
    ld a,(hl)
    cp ' '
    jr c,.old
    cp 127
    jr nc,.old
    inc hl
    djnz .sig
    ld hl,31
    ld (tk_ins),hl
    ld hl,BUF + 950
    ld de,BUF + 952
    call .orders
    ; channels from the signature
    ld hl,(BUF + 1080)          ; L, H = its first two characters
    ld de,(BUF + 1082)
    ld a,4
    ld b,a
    ld a,e
    cp 'C' : jr nz,.xchn        ; "xxCH"
    ld a,d
    cp 'H' : jr z,.xxch
.xchn:
    ld a,d                      ; "xCHN"
    cp 'N' : jr nz,.flt
    ld a,l
    sub '0'
    cp 10
    jr nc,.chn
    ld b,a
    jr .chn
.xxch:
    ld a,l
    sub '0'
    cp 10
    jr nc,.chn
    ld b,a
    add a,a : add a,a : add a,b : add a,a  ; * 10
    ld b,a
    ld a,h
    sub '0'
    cp 10
    jr nc,.chn
    add a,b
    ld b,a
    jr .chn
.flt:
    ld a,l                      ; FLT8, OCTA, CD81: 8
    cp 'O' : jr z,.ch8
    cp 'C' : jr z,.ch8
    cp 'F' : jr nz,.chn
    ld a,d
    cp '8'
    jr nz,.chn
.ch8:
    ld b,8
.chn:
    ld l,b
    ld h,0
    ld (tk_chn),hl
    ld hl,s_tk_amiga
    ld de,tk_trk
    call sapp
    ld hl,BUF + 1080
    ld bc,4
    ldir
    xor a
    ld (de),a
    ret
.old:
    ld hl,15
    ld (tk_ins),hl
    ld hl,4
    ld (tk_chn),hl
    ld hl,BUF + 470
    ld de,BUF + 472
    call .orders
    ld hl,s_tk_amiga15
    ld de,tk_trk
    jp sapp0
;; HL = the length byte, DE = the 128 orders: tk_len, tk_pat = the highest + 1
.orders:
    ld a,(hl)
    ld l,a
    ld h,0
    ld (tk_len),hl
    ld b,128
    ld c,0
.o:
    ld a,(de)
    cp c
    jr c,.lo
    ld c,a
.lo:
    inc de
    djnz .o
    ld l,c
    ld h,0
    inc hl
    ld (tk_pat),hl
    ret

s_l_trk:    db "Tracker:",0
s_l_chn:    db "Channels:",0
s_l_ins:    db "Instruments:",0
s_l_pat:    db "Patterns:",0
s_l_load:   db "Load",0
s_tk_keys:  db "Spc:next P:prev S:pause A:spectrum Esc:exit",0
s_tk_load:  db "Loading...",0
s_tk_err:   db "ESP32 error ",0
s_tk_xm:    db "XM module",0
s_tk_xmz:   db "XMZ module",0
s_tk_s3m:   db "S3M module",0
s_tk_mod:   db "MOD module",0
s_tk_pos:   db "   Pos ",0
s_tk_pat:   db "   Pattern ",0
s_tk_row:   db "   Row ",0
s_tk_bpm:   db "   BPM ",0
s_tk_zip:   db "XM, packed (zlib)",0
s_tk_st3:   db "Scream Tracker ",0
s_tk_imago: db "Imago Orpheus",0
s_tk_it:    db "Impulse Tracker",0
s_tk_schism: db "Schism Tracker",0
s_tk_mpt:   db "OpenMPT",0
s_tk_s3mf:  db "S3M",0
s_tk_nomem: db "Too big for ESP32",0
s_tk_amiga: db "Amiga MOD, ",0
s_tk_amiga15: db "Amiga MOD, 15 samples",0
tk_zero:    dd 0
tk_chunk:   dd TK_CHUNK

;; Variables: copied in with the code, set up by tk_play / tk_head
tk_type     db 0
tk_handle   db 0
tk_on       db 0
tk_cmd      db 0
tk_err      db 0
tk_n        dw 0
tk_pos      dd 0
tk_tmp      dd 0
tk_el       dw 0
tk_tot      dw 0
tk_chn      dw 0
tk_ins      dw 0
tk_pat      dw 0
tk_len      dw 0
tk_info     ds TINFO_LEN
tk_name     ds 29
tk_trk      ds 24
