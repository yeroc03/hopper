BEGIN TRANSACTION;
CREATE TABLE files (
    id          INTEGER PRIMARY KEY,
    path        TEXT NOT NULL UNIQUE,            -- relative to the input folder
    inode       INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    state       TEXT NOT NULL,                   -- waiting | in_job | handled | gone
    first_seen  TEXT NOT NULL,
    last_change TEXT NOT NULL,
    job_id      INTEGER
);
INSERT INTO "files" VALUES(1,'Rel/a-keep.mkv',1237401,3,1797870917950806452,'handled','2027-01-15T02:00:10-06:00','2027-01-15T02:00:10-06:00',1);
INSERT INTO "files" VALUES(2,'Rel/b-tag.mp3',1237402,3,1797870917950851194,'handled','2027-01-15T02:00:10-06:00','2027-01-15T02:00:10-06:00',1);
INSERT INTO "files" VALUES(3,'Rel/c-enc.mov',1237403,3,1797870917950888450,'handled','2027-01-15T02:00:10-06:00','2027-01-15T02:00:10-06:00',1);
INSERT INTO "files" VALUES(4,'Rel/d-odd.mkv',1237404,3,1797870917950920129,'handled','2027-01-15T02:00:10-06:00','2027-01-15T02:00:10-06:00',1);
INSERT INTO "files" VALUES(5,'Rel/e-plain.nfo',1237405,3,1797870917950953203,'handled','2027-01-15T02:00:10-06:00','2027-01-15T02:00:10-06:00',1);
INSERT INTO "files" VALUES(6,'Again/a-keep.mkv',1237408,3,1797870918029054384,'handled','2027-01-15T02:01:33-06:00','2027-01-15T02:01:33-06:00',2);
INSERT INTO "files" VALUES(7,'Clash/a-keep.mkv',1237415,9,1797870918076286582,'handled','2027-01-15T02:02:55-06:00','2027-01-15T02:02:55-06:00',3);
INSERT INTO "files" VALUES(8,'Clash/c-enc.mov',1237416,5,1797870918076365598,'handled','2027-01-15T02:02:55-06:00','2027-01-15T02:02:55-06:00',3);
INSERT INTO "files" VALUES(9,'T/by-hand.txt',1237445,1,1797870918135317961,'handled','2027-01-15T02:04:17-06:00','2027-01-15T02:04:17-06:00',4);
INSERT INTO "files" VALUES(10,'T/by-script.txt',1237439,1,1797870918135265406,'handled','2027-01-15T02:04:17-06:00','2027-01-15T02:04:17-06:00',4);
INSERT INTO "files" VALUES(11,'T/x.nfo',1237438,1,1797870918135188051,'handled','2027-01-15T02:04:17-06:00','2027-01-15T02:04:17-06:00',4);
INSERT INTO "files" VALUES(12,'R/r-keep.mkv',1237452,3,1797870918219720930,'handled','2027-01-15T02:12:20-06:00','2027-01-15T02:12:20-06:00',5);
INSERT INTO "files" VALUES(13,'R/s-enc.mov',1237463,3,1797870918219774037,'handled','2027-01-15T02:12:20-06:00','2027-01-15T02:12:20-06:00',5);
INSERT INTO "files" VALUES(14,'Q/p-odd.mkv',1237520,3,1797870918308478957,'handled','2027-01-15T02:15:26-06:00','2027-01-15T02:15:26-06:00',7);
INSERT INTO "files" VALUES(15,'Q/q-odd.mkv',1237508,3,1797870918308424288,'handled','2027-01-15T02:13:43-06:00','2027-01-15T02:13:43-06:00',7);
INSERT INTO "files" VALUES(16,'New/n-keep.mkv',1237515,3,1797870918492860150,'handled','2027-01-15T02:16:49-06:00','2027-01-15T02:16:49-06:00',8);
INSERT INTO "files" VALUES(17,'New/o-odd.mkv',1237516,3,1797870918492938648,'handled','2027-01-15T02:16:49-06:00','2027-01-15T02:16:49-06:00',8);
INSERT INTO "files" VALUES(18,'Del/z-keep.mkv',1237531,3,1797870918679045881,'gone','2027-01-15T02:18:15-06:00','2027-01-15T02:19:27-06:00',10);
INSERT INTO "files" VALUES(19,'Left/waiting-keep.mkv',1237518,3,1797870918735646819,'waiting','2027-01-15T02:19:47-06:00','2027-01-15T02:19:47-06:00',NULL);
CREATE TABLE history (
    id       INTEGER PRIMARY KEY,
    at       TEXT NOT NULL,
    job      TEXT,
    event    TEXT NOT NULL,
    detail   TEXT
);
INSERT INTO "history" VALUES(1,'2027-01-15T02:00:00-06:00',NULL,'started','hopper 0.12.1, movies watching /volume2/movies/share/_download');
INSERT INTO "history" VALUES(2,'2027-01-15T02:00:00-06:00',NULL,'made a folder','the output folder /volume2/movies/share/processed');
INSERT INTO "history" VALUES(3,'2027-01-15T02:00:00-06:00',NULL,'made a folder','the unprocessed folder /volume2/movies/share/_unprocessed');
INSERT INTO "history" VALUES(4,'2027-01-15T02:00:00-06:00',NULL,'made a folder','the workspace folder /volume2/movies/share/.hopper/movies');
INSERT INTO "history" VALUES(5,'2027-01-15T02:00:00-06:00',NULL,'first scan','0 files already here recorded as seen; `hopper reset all` would process them');
INSERT INTO "history" VALUES(6,'2027-01-15T02:00:10-06:00',NULL,'arrived','Rel/ (5 files)');
INSERT INTO "history" VALUES(7,'2027-01-15T02:01:21-06:00','movies-0001','job started','5 files, processor');
INSERT INTO "history" VALUES(8,'2027-01-15T02:01:21-06:00',NULL,'alert','movies: real copies, not reflinks: movies-0001: 5 files were copied in full because /volume2/movies/share/.hopper/movies can''t make reflinks. That costs space and time.');
INSERT INTO "history" VALUES(9,'2027-01-15T02:01:23-06:00','movies-0001','script finished','processor exited with 0');
INSERT INTO "history" VALUES(10,'2027-01-15T02:01:23-06:00','movies-0001','unprocessed','2 files in /volume2/movies/share/_unprocessed/movies-0001');
INSERT INTO "history" VALUES(11,'2027-01-15T02:01:23-06:00','movies-0001','published','1 consumed, 1 extra processed, 2 processed, 2 unprocessed');
INSERT INTO "history" VALUES(12,'2027-01-15T02:01:23-06:00','movies-0001','job done','1 consumed, 1 extra processed, 2 processed, 2 unprocessed');
INSERT INTO "history" VALUES(13,'2027-01-15T02:01:33-06:00',NULL,'arrived','Again/a-keep.mkv');
INSERT INTO "history" VALUES(14,'2027-01-15T02:02:44-06:00','movies-0002','job started','1 file, processor');
INSERT INTO "history" VALUES(15,'2027-01-15T02:02:45-06:00','movies-0002','script finished','processor exited with 0');
INSERT INTO "history" VALUES(16,'2027-01-15T02:02:45-06:00','movies-0002','published','1 duplicate');
INSERT INTO "history" VALUES(17,'2027-01-15T02:02:45-06:00','movies-0002','job done','1 duplicate');
INSERT INTO "history" VALUES(18,'2027-01-15T02:02:55-06:00',NULL,'arrived','Clash/ (2 files)');
INSERT INTO "history" VALUES(19,'2027-01-15T02:04:06-06:00','movies-0003','job started','2 files, processor');
INSERT INTO "history" VALUES(20,'2027-01-15T02:04:07-06:00','movies-0003','script finished','processor exited with 0');
INSERT INTO "history" VALUES(21,'2027-01-15T02:04:07-06:00','movies-0003','unprocessed','2 files in /volume2/movies/share/_unprocessed/movies-0003');
INSERT INTO "history" VALUES(22,'2027-01-15T02:04:07-06:00','movies-0003','published','1 consumed, 1 extra unprocessed, 1 unprocessed');
INSERT INTO "history" VALUES(23,'2027-01-15T02:04:07-06:00','movies-0003','job done','1 consumed, 1 extra unprocessed, 1 unprocessed');
INSERT INTO "history" VALUES(24,'2027-01-15T02:04:07-06:00',NULL,'stopped',NULL);
INSERT INTO "history" VALUES(25,'2027-01-15T02:04:07-06:00',NULL,'started','hopper 0.12.1, movies watching /volume2/movies/share/_download');
INSERT INTO "history" VALUES(26,'2027-01-15T02:04:17-06:00',NULL,'arrived','T/ (3 files)');
INSERT INTO "history" VALUES(27,'2027-01-15T02:05:28-06:00','movies-0004','job started','3 files, processor');
INSERT INTO "history" VALUES(28,'2027-01-15T02:05:28-06:00',NULL,'alert','movies: real copies, not reflinks: movies-0004: 3 files were copied in full because /volume2/movies/share/.hopper/movies can''t make reflinks. That costs space and time.');
INSERT INTO "history" VALUES(29,'2027-01-15T02:05:29-06:00','movies-0004','script finished','processor exited with 0');
INSERT INTO "history" VALUES(30,'2027-01-15T02:05:29-06:00','movies-0004','unprocessed','3 files in /volume2/movies/share/_unprocessed/movies-0004');
INSERT INTO "history" VALUES(31,'2027-01-15T02:05:29-06:00','movies-0004','published','3 unprocessed');
INSERT INTO "history" VALUES(32,'2027-01-15T02:05:29-06:00','movies-0004','trashed','cleanup deleted 1 leftovers');
INSERT INTO "history" VALUES(33,'2027-01-15T02:05:30-06:00','movies-0004','trashed','sweep deleted 1 leftovers');
INSERT INTO "history" VALUES(34,'2027-01-15T02:05:30-06:00','movies-0004','job done','2 trashed, 1 unprocessed');
INSERT INTO "history" VALUES(35,'2027-01-15T02:12:10-06:00','movies-0004','cleared','1 file no longer in /volume2/movies/share/_unprocessed/movies-0004: taken out by hand');
INSERT INTO "history" VALUES(36,'2027-01-15T02:12:20-06:00',NULL,'arrived','R/ (2 files)');
INSERT INTO "history" VALUES(37,'2027-01-15T02:13:31-06:00','movies-0005','job started','2 files, processor');
INSERT INTO "history" VALUES(38,'2027-01-15T02:13:32-06:00','movies-0005','script finished','processor exited with 0');
INSERT INTO "history" VALUES(39,'2027-01-15T02:13:32-06:00','movies-0005','published','1 consumed, 1 extra processed, 1 processed');
INSERT INTO "history" VALUES(40,'2027-01-15T02:13:33-06:00','movies-0005','job done','1 consumed, 1 extra processed, 1 processed');
INSERT INTO "history" VALUES(41,'2027-01-15T02:13:33-06:00','movies-0005','reverted','3 files taken out of /volume2/movies/share/processed into /volume2/movies/share/_unprocessed/movies-0005 (by doug)');
INSERT INTO "history" VALUES(42,'2027-01-15T02:13:33-06:00','movies-0005','request revert','ok: movies-0005: reverted 3 files into /volume2/movies/share/_unprocessed/movies-0005 (by doug)');
INSERT INTO "history" VALUES(43,'2027-01-15T02:13:43-06:00',NULL,'arrived','Q/ (2 files)');
INSERT INTO "history" VALUES(44,'2027-01-15T02:14:54-06:00','movies-0006','job started','2 files, processor');
INSERT INTO "history" VALUES(45,'2027-01-15T02:14:55-06:00','movies-0006','script finished','processor exited with 0');
INSERT INTO "history" VALUES(46,'2027-01-15T02:14:55-06:00','movies-0006','unprocessed','2 files in /volume2/movies/share/_unprocessed/movies-0006');
INSERT INTO "history" VALUES(47,'2027-01-15T02:14:55-06:00','movies-0006','published','2 unprocessed');
INSERT INTO "history" VALUES(48,'2027-01-15T02:14:56-06:00','movies-0006','job done','2 unprocessed');
INSERT INTO "history" VALUES(49,'2027-01-15T02:15:16-06:00','movies-0006','request retry','ok: movies-0006: 1 queued again, 1 put back in /volume2/movies/share/_download (by doug)');
INSERT INTO "history" VALUES(50,'2027-01-15T02:15:26-06:00',NULL,'arrived','Q/p-odd.mkv');
INSERT INTO "history" VALUES(51,'2027-01-15T02:16:37-06:00','movies-0007','job started','2 files, processor');
INSERT INTO "history" VALUES(52,'2027-01-15T02:16:38-06:00','movies-0007','script finished','processor exited with 0');
INSERT INTO "history" VALUES(53,'2027-01-15T02:16:38-06:00','movies-0007','unprocessed','2 files in /volume2/movies/share/_unprocessed/movies-0007');
INSERT INTO "history" VALUES(54,'2027-01-15T02:16:38-06:00','movies-0007','published','2 unprocessed');
INSERT INTO "history" VALUES(55,'2027-01-15T02:16:39-06:00','movies-0007','job done','2 unprocessed');
INSERT INTO "history" VALUES(56,'2027-01-15T02:16:39-06:00',NULL,'stopped',NULL);
INSERT INTO "history" VALUES(57,'2027-01-15T02:16:39-06:00',NULL,'started','hopper 0.12.1, movies watching /volume2/movies/share/_download');
INSERT INTO "history" VALUES(58,'2027-01-15T02:16:49-06:00',NULL,'arrived','New/ (2 files)');
INSERT INTO "history" VALUES(59,'2027-01-15T02:18:00-06:00','movies-0008','job started','2 files, processor --fast ''two words''');
INSERT INTO "history" VALUES(60,'2027-01-15T02:18:00-06:00',NULL,'alert','movies: real copies, not reflinks: movies-0008: 2 files were copied in full because /volume2/movies/share/.hopper/movies can''t make reflinks. That costs space and time.');
INSERT INTO "history" VALUES(61,'2027-01-15T02:18:01-06:00','movies-0008','script finished','processor exited with 0');
INSERT INTO "history" VALUES(62,'2027-01-15T02:18:01-06:00','movies-0008','unprocessed','1 files in /volume2/movies/share/_unprocessed/movies-0008');
INSERT INTO "history" VALUES(63,'2027-01-15T02:18:01-06:00','movies-0008','published','1 processed, 1 unprocessed');
INSERT INTO "history" VALUES(64,'2027-01-15T02:18:02-06:00','movies-0008','job done','1 processed, 1 unprocessed');
INSERT INTO "history" VALUES(65,'2027-01-15T02:18:02-06:00',NULL,'request dry_run','ok: movies-dry-0001 queued: copy *.mkv over /volume2/movies/share/_download, starting now (by doug)');
INSERT INTO "history" VALUES(66,'2027-01-15T02:18:02-06:00','movies-dry-0001','dry run started','17 files from /volume2/movies/share/_download, copy *.mkv');
INSERT INTO "history" VALUES(67,'2027-01-15T02:18:05-06:00','movies-dry-0001','script finished','copy exited with 0');
INSERT INTO "history" VALUES(68,'2027-01-15T02:18:05-06:00','movies-dry-0001','dry run reported','9 process, 8 unprocessed; report: /volume2/movies/data/dry-runs/movies-dry-0001.tsv');
INSERT INTO "history" VALUES(69,'2027-01-15T02:18:05-06:00',NULL,'stopped',NULL);
INSERT INTO "history" VALUES(70,'2027-01-15T02:18:05-06:00',NULL,'started','hopper 0.12.1, movies watching /volume2/movies/share/_download');
INSERT INTO "history" VALUES(71,'2027-01-15T02:18:15-06:00',NULL,'arrived','Del/z-keep.mkv');
INSERT INTO "history" VALUES(72,'2027-01-15T02:19:26-06:00','movies-0009','job started','1 file, processor --fast ''two words''');
INSERT INTO "history" VALUES(73,'2027-01-15T02:19:26-06:00',NULL,'alert','movies: real copies, not reflinks: movies-0009: 1 files were copied in full because /volume2/movies/share/.hopper/movies can''t make reflinks. That costs space and time.');
INSERT INTO "history" VALUES(74,'2027-01-15T02:19:27-06:00','movies-0009','script finished','processor exited with 0');
INSERT INTO "history" VALUES(75,'2027-01-15T02:19:27-06:00','movies-0009','published','1 processed');
INSERT INTO "history" VALUES(76,'2027-01-15T02:19:27-06:00','movies-0009','deleted originals','removed 1 originals from /volume2/movies/share/_download');
INSERT INTO "history" VALUES(77,'2027-01-15T02:19:27-06:00','movies-0009','job done','1 processed');
INSERT INTO "history" VALUES(78,'2027-01-15T02:19:47-06:00',NULL,'arrived','Left/waiting-keep.mkv');
INSERT INTO "history" VALUES(79,'2027-01-15T02:19:47-06:00',NULL,'stopped',NULL);
CREATE TABLE job_extras (
    job_id     INTEGER NOT NULL,
    path       TEXT NOT NULL,                    -- relative to output/
    outcome    TEXT NOT NULL,                    -- processed | duplicate | unprocessed | trashed | cleared | reverting
    final_path TEXT,                             -- as in job_files
    reason     TEXT,
    inode      INTEGER,                          -- its identity, as placed (revert checks it)
    gen        INTEGER,                          -- its inode's generation
    reverted   TEXT,                             -- as in job_files
    reverted_from TEXT,
    PRIMARY KEY (job_id, path)
);
INSERT INTO "job_extras" VALUES(1,'enc/c-enc.mov.mp4','processed','enc/c-enc.mov.mp4',NULL,1237431,-1373711716,NULL,NULL);
INSERT INTO "job_extras" VALUES(3,'enc/c-enc.mov.mp4','unprocessed','movies-0003/_extras/enc/c-enc.mov.mp4','made by processor, not placed as enc/c-enc.mov.mp4 (a different file already has that name)',1237453,-145339517,NULL,NULL);
INSERT INTO "job_extras" VALUES(5,'enc/s-enc.mov.mp4','unprocessed','movies-0005/_extras/enc/s-enc.mov.mp4','reverted by doug: made by processor, was enc/s-enc.mov.mp4 in the output folder',1237504,-30021648,'2027-01-15T02:13:33-06:00','enc/s-enc.mov.mp4');
CREATE TABLE job_files (
    job_id       INTEGER NOT NULL,
    path         TEXT NOT NULL,                  -- relative to the input folder (or a dry run's source)
    inode        INTEGER NOT NULL,               -- the original's
    size         INTEGER NOT NULL,
    mtime_ns     INTEGER NOT NULL,
    staged_inode INTEGER,                        -- the copy in the job folder: how it's followed
    staged_gen   INTEGER,                        -- its inode's generation (inode numbers get reused)
    outcome      TEXT,                           -- processed | duplicate | unprocessed | trashed | cleared | consumed | lost | retried | reverting
                                                 -- (reverting: while revert moves it)
    final_path   TEXT,                           -- where it is now, relative to the folder its outcome names
    reason       TEXT,
    removed      TEXT,                           -- when the built-in delete removed its original
    reverted     TEXT,                           -- when revert took it out of the output folder
    reverted_from TEXT,                          -- where it was there, relative to the output folder
    PRIMARY KEY (job_id, path)
);
INSERT INTO "job_files" VALUES(1,'Rel/a-keep.mkv',1237401,3,1797870917950806452,1237418,346811897,'processed','lib/a-keep.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(1,'Rel/b-tag.mp3',1237402,3,1797870917950851194,1237419,-1102228192,'processed','lib/b-tag.mp3',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(1,'Rel/c-enc.mov',1237403,3,1797870917950888450,1237420,-894912645,'consumed',NULL,'removed by processor',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(1,'Rel/d-odd.mkv',1237404,3,1797870917950920129,1237421,-2101316061,'unprocessed','movies-0001/Rel/d-odd.mkv','processor: TheTVDB: multiple options (a, b)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(1,'Rel/e-plain.nfo',1237405,3,1797870917950953203,1237422,148978788,'unprocessed','movies-0001/Rel/e-plain.nfo','left in the job folder by processor',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(2,'Again/a-keep.mkv',1237408,3,1797870918029054384,1237439,755031599,'duplicate','lib/a-keep.mkv','an identical file is already in the library',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(3,'Clash/a-keep.mkv',1237415,9,1797870918076286582,1237448,-2132510613,'unprocessed','movies-0003/Clash/a-keep.mkv','already in the library as lib/a-keep.mkv (a different file already has that name)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(3,'Clash/c-enc.mov',1237416,5,1797870918076365598,1237449,971720291,'consumed',NULL,'removed by processor',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(4,'T/by-hand.txt',1237445,1,1797870918135317961,1237469,-1092391447,'cleared','movies-0004/T/by-hand.txt','no longer in the unprocessed folder: taken out by hand (moved or deleted)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(4,'T/by-script.txt',1237439,1,1797870918135265406,1237470,2098048255,'trashed','movies-0004/T/by-script.txt','deleted by sweep (left in the job folder by processor)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(4,'T/x.nfo',1237438,1,1797870918135188051,1237471,843802271,'trashed','movies-0004/T/x.nfo','deleted by cleanup (*.nfo)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(5,'R/r-keep.mkv',1237452,3,1797870918219720930,1237498,-906190305,'unprocessed','movies-0005/R/r-keep.mkv','reverted by doug: was lib/r-keep.mkv in the output folder',NULL,'2027-01-15T02:13:33-06:00','lib/r-keep.mkv');
INSERT INTO "job_files" VALUES(5,'R/s-enc.mov',1237463,3,1797870918219774037,1237499,1585927754,'unprocessed','movies-0005/R/s-enc.mov','reverted by doug: a fresh copy of the original, which processor had made into something else',NULL,'2027-01-15T02:13:33-06:00',NULL);
INSERT INTO "job_files" VALUES(6,'Q/p-odd.mkv',1237510,3,1797870918308478957,1237520,-669419609,'retried',NULL,'put back in the input folder by retry (processor: TheTVDB: multiple options (a, b))',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(6,'Q/q-odd.mkv',1237508,3,1797870918308424288,1237525,-1333823894,'retried',NULL,'queued again by retry (processor: TheTVDB: multiple options (a, b))',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(7,'Q/q-odd.mkv',1237508,3,1797870918308424288,1237528,1160905921,'unprocessed','movies-0007/Q/q-odd.mkv','processor: TheTVDB: multiple options (a, b)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(7,'Q/p-odd.mkv',1237520,3,1797870918308478957,1237527,179026328,'unprocessed','movies-0007/Q/p-odd.mkv','processor: TheTVDB: multiple options (a, b)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(8,'New/n-keep.mkv',1237515,3,1797870918492860150,1237541,1191908145,'processed','lib/n-keep.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(8,'New/o-odd.mkv',1237516,3,1797870918492938648,1237542,-1125508613,'unprocessed','movies-0008/New/o-odd.mkv','processor: TheTVDB: multiple options (a, b)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Again/a-keep.mkv',1237408,3,1797870918029054384,1237564,-1814184571,'process','Again/a-keep.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Clash/a-keep.mkv',1237415,9,1797870918076286582,1237566,1220324650,'process','Clash/a-keep.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Clash/c-enc.mov',1237416,5,1797870918076365598,1237567,58813446,'unprocessed','Clash/c-enc.mov','copy: no rule names it (*.mkv)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'New/n-keep.mkv',1237515,3,1797870918492860150,1237572,1412945922,'process','New/n-keep.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'New/o-odd.mkv',1237516,3,1797870918492938648,1237573,-512919971,'process','New/o-odd.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Q/p-odd.mkv',1237520,3,1797870918308478957,1237575,339645563,'process','Q/p-odd.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Q/q-odd.mkv',1237508,3,1797870918308424288,1237576,49577311,'process','Q/q-odd.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'R/r-keep.mkv',1237452,3,1797870918219720930,1237578,-1398511568,'process','R/r-keep.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'R/s-enc.mov',1237463,3,1797870918219774037,1237579,-641390302,'unprocessed','R/s-enc.mov','copy: no rule names it (*.mkv)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Rel/a-keep.mkv',1237401,3,1797870917950806452,1237582,-319371011,'process','Rel/a-keep.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Rel/b-tag.mp3',1237402,3,1797870917950851194,1237583,-1099428294,'unprocessed','Rel/b-tag.mp3','copy: no rule names it (*.mkv)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Rel/c-enc.mov',1237403,3,1797870917950888450,1237584,-189698444,'unprocessed','Rel/c-enc.mov','copy: no rule names it (*.mkv)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Rel/d-odd.mkv',1237404,3,1797870917950920129,1237588,634295708,'process','Rel/d-odd.mkv',NULL,NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'Rel/e-plain.nfo',1237405,3,1797870917950953203,1237589,-1596951557,'unprocessed','Rel/e-plain.nfo','copy: no rule names it (*.mkv)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'T/by-hand.txt',1237445,1,1797870918135317961,1237591,951070199,'unprocessed','T/by-hand.txt','copy: no rule names it (*.mkv)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'T/by-script.txt',1237439,1,1797870918135265406,1237592,213643062,'unprocessed','T/by-script.txt','copy: no rule names it (*.mkv)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(9,'T/x.nfo',1237438,1,1797870918135188051,1237593,1047171680,'unprocessed','T/x.nfo','copy: no rule names it (*.mkv)',NULL,NULL,NULL);
INSERT INTO "job_files" VALUES(10,'Del/z-keep.mkv',1237531,3,1797870918679045881,1237565,-1552419567,'processed','lib/z-keep.mkv',NULL,'2027-01-15T02:19:27-06:00',NULL,NULL);
CREATE TABLE jobs (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL UNIQUE,
    kind           TEXT NOT NULL,                -- job | dry
    number         INTEGER NOT NULL,
    state          TEXT NOT NULL,                -- queued | staging | running | publishing | reporting | post | done | failed
    attempt        INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL,
    process_script TEXT,                         -- what ran, by name: filebot, move, copy, none
    process_args   TEXT,                         -- JSON: its own arguments, ["TheMovieDB", "{ny}"]
    script_sha256  TEXT,                         -- the checksum of the processor (its folder) that ran
    started_at     TEXT,
    finished_at    TEXT,
    exit_code      INTEGER,
    reason         TEXT,
    progress       TEXT,                         -- the last line the processor wrote to .progress
    folder         TEXT,                         -- the job folder, while it exists
    post_index     INTEGER NOT NULL DEFAULT 0,   -- postprocess steps finished so far
    counts         TEXT,                         -- JSON: {"processed": 3, ...}
    source         TEXT,                         -- dry runs: the folder read
    file_limit     INTEGER,                      -- dry runs: at most this many files
    report         TEXT,                         -- dry runs: the report's path
    UNIQUE (kind, number)
);
INSERT INTO "jobs" VALUES(1,'movies-0001','job',1,'done',1,'2027-01-15T02:01:21-06:00','processor',NULL,'6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:01:21-06:00','2027-01-15T02:01:23-06:00',0,NULL,NULL,NULL,0,'{"consumed": 1, "extra processed": 1, "processed": 2, "unprocessed": 2}',NULL,NULL,NULL);
INSERT INTO "jobs" VALUES(2,'movies-0002','job',2,'done',1,'2027-01-15T02:02:44-06:00','processor',NULL,'6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:02:44-06:00','2027-01-15T02:02:45-06:00',0,NULL,NULL,NULL,0,'{"duplicate": 1}',NULL,NULL,NULL);
INSERT INTO "jobs" VALUES(3,'movies-0003','job',3,'done',1,'2027-01-15T02:04:06-06:00','processor',NULL,'6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:04:06-06:00','2027-01-15T02:04:07-06:00',0,NULL,NULL,NULL,0,'{"consumed": 1, "extra unprocessed": 1, "unprocessed": 1}',NULL,NULL,NULL);
INSERT INTO "jobs" VALUES(4,'movies-0004','job',4,'done',1,'2027-01-15T02:05:28-06:00','processor',NULL,'6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:05:28-06:00','2027-01-15T02:05:30-06:00',0,NULL,NULL,NULL,2,'{"cleared": 1, "trashed": 2}',NULL,NULL,NULL);
INSERT INTO "jobs" VALUES(5,'movies-0005','job',5,'done',1,'2027-01-15T02:13:31-06:00','processor',NULL,'6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:13:31-06:00','2027-01-15T02:13:33-06:00',0,NULL,NULL,NULL,2,'{"extra unprocessed": 1, "unprocessed": 2}',NULL,NULL,NULL);
INSERT INTO "jobs" VALUES(6,'movies-0006','job',6,'done',1,'2027-01-15T02:14:54-06:00','processor',NULL,'6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:14:54-06:00','2027-01-15T02:14:56-06:00',0,NULL,NULL,NULL,2,'{"unprocessed": 2}',NULL,NULL,NULL);
INSERT INTO "jobs" VALUES(7,'movies-0007','job',7,'done',1,'2027-01-15T02:16:37-06:00','processor',NULL,'6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:16:37-06:00','2027-01-15T02:16:39-06:00',0,NULL,NULL,NULL,2,'{"unprocessed": 2}',NULL,NULL,NULL);
INSERT INTO "jobs" VALUES(8,'movies-0008','job',8,'done',1,'2027-01-15T02:18:00-06:00','processor','["--fast", "two words"]','6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:18:00-06:00','2027-01-15T02:18:02-06:00',0,NULL,NULL,NULL,2,'{"processed": 1, "unprocessed": 1}',NULL,NULL,NULL);
INSERT INTO "jobs" VALUES(9,'movies-dry-0001','dry',1,'done',1,'2027-01-15T02:18:02-06:00','copy','["*.mkv"]','a47ab360f30bb9c9c5138ea8b10e4960a31398e37e0a53fbf013da729a667bec','2027-01-15T02:18:02-06:00','2027-01-15T02:18:05-06:00',0,NULL,NULL,NULL,0,'{"process": 9, "unprocessed": 8}','/volume2/movies/share/_download',NULL,'/volume2/movies/data/dry-runs/movies-dry-0001.tsv');
INSERT INTO "jobs" VALUES(10,'movies-0009','job',9,'done',1,'2027-01-15T02:19:26-06:00','processor','["--fast", "two words"]','6ba170fd391e75b206f454d96040b844a7b74a5985a906dac4f1f702adda6ad8','2027-01-15T02:19:26-06:00','2027-01-15T02:19:27-06:00',0,NULL,NULL,NULL,1,'{"processed": 1}',NULL,NULL,NULL);
CREATE TABLE kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT INTO "kv" VALUES('schema_version','3');
INSERT INTO "kv" VALUES('hopper_id','622e416f');
INSERT INTO "kv" VALUES('config','{"config": {"data_dir": "/volume2/movies/data", "first_scan": "now", "git_token_file": null, "input_dir": "/volume2/movies/share/_download", "library_dir": "/home/claude/hopper-0.12.1/library", "max_attempts": 2, "max_files": 500, "name": "movies", "output_dir": "/volume2/movies/share/processed", "postprocess": ["delete"], "postprocess_timeout_seconds": 300, "process": "/volume2/movies/processor --fast ''two words''", "process_timeout_minutes": 120, "quiet_seconds": 60, "scan_seconds": 10, "staging": "reflink-or-copy", "stalled_minutes": 30, "temp_patterns": [".syncthing.*.tmp", "~syncthing~*.tmp", "*.part", "*.partial", "*.crdownload", "*.!qB", "*.!ut"], "unprocessed_dir": "/volume2/movies/share/_unprocessed", "workspace_dir": "/volume2/movies/share/.hopper/movies"}, "id": "622e416f", "version": "0.12.1"}');
INSERT INTO "kv" VALUES('started_at','2027-01-15T02:18:05-06:00');
INSERT INTO "kv" VALUES('version','0.12.1');
INSERT INTO "kv" VALUES('processor','{"commits": {}, "consumes": null, "needs_docker": null}');
CREATE TABLE post_runs (
    id          INTEGER PRIMARY KEY,
    job_id      INTEGER NOT NULL,
    position    INTEGER NOT NULL,
    script      TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT,
    exit_code   INTEGER,
    reason      TEXT
);
INSERT INTO "post_runs" VALUES(1,4,0,'cleanup *.nfo','2027-01-15T02:05:29-06:00','2027-01-15T02:05:29-06:00',0,'deleted 1 leftovers');
INSERT INTO "post_runs" VALUES(2,4,1,'sweep','2027-01-15T02:05:29-06:00','2027-01-15T02:05:30-06:00',0,NULL);
INSERT INTO "post_runs" VALUES(3,5,0,'cleanup *.nfo','2027-01-15T02:13:32-06:00','2027-01-15T02:13:32-06:00',0,'deleted 0 leftovers');
INSERT INTO "post_runs" VALUES(4,5,1,'sweep','2027-01-15T02:13:32-06:00','2027-01-15T02:13:33-06:00',0,NULL);
INSERT INTO "post_runs" VALUES(5,6,0,'cleanup *.nfo','2027-01-15T02:14:55-06:00','2027-01-15T02:14:55-06:00',0,'deleted 0 leftovers');
INSERT INTO "post_runs" VALUES(6,6,1,'sweep','2027-01-15T02:14:55-06:00','2027-01-15T02:14:56-06:00',0,NULL);
INSERT INTO "post_runs" VALUES(7,7,0,'cleanup *.nfo','2027-01-15T02:16:38-06:00','2027-01-15T02:16:38-06:00',0,'deleted 0 leftovers');
INSERT INTO "post_runs" VALUES(8,7,1,'sweep','2027-01-15T02:16:38-06:00','2027-01-15T02:16:39-06:00',0,NULL);
INSERT INTO "post_runs" VALUES(9,8,0,'cleanup *.nfo','2027-01-15T02:18:01-06:00','2027-01-15T02:18:01-06:00',0,'deleted 0 leftovers');
INSERT INTO "post_runs" VALUES(10,8,1,'sweep','2027-01-15T02:18:01-06:00','2027-01-15T02:18:02-06:00',0,NULL);
INSERT INTO "post_runs" VALUES(11,10,0,'delete','2027-01-15T02:19:27-06:00','2027-01-15T02:19:27-06:00',0,'removed 1 originals from /volume2/movies/share/_download');
CREATE TABLE state (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    paused        INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'idle',
    status_detail TEXT,
    seeded        INTEGER NOT NULL DEFAULT 0,   -- 1 once the first scan has run
    reset_at      TEXT,
    reset_mode    TEXT                           -- now | all
);
INSERT INTO "state" VALUES(1,0,'settling','1 files waiting for a quiet folder',1,NULL,NULL);
CREATE INDEX files_state ON files (state);
CREATE INDEX job_files_path ON job_files (path);
CREATE INDEX job_files_final ON job_files (final_path);
CREATE INDEX job_extras_final ON job_extras (final_path);
CREATE INDEX history_job ON history (job, id);
COMMIT;
