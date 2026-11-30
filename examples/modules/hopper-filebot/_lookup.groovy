// _lookup.groovy: the hopper-filebot module's lookup of candidates' IDs, run by FileBot
// (in its own container, as the module runs it) when FileBot couldn't choose:
//
//   filebot -script _lookup.groovy --def db=TheTVDB names=/scratch/job/x/names.txt out=/scratch/job/x/found.tsv
//
// names: one name per line, the candidates FileBot listed. They're read from the file,
//        never put into code.
// out:   one line per search result that is one of those names (the same name, or the
//        name without a "(2024)" FileBot added):
//        the name searched <tab> ID <tab> the name found <tab> year first aired <tab> network
//
// A database it can't search, or a search that fails, is said on stderr and leaves that
// name out; _ids.py then says to look the ID up by hand.

def setting = { String name ->
    def value = null
    try { value = _def[name] } catch (ignored) { }
    if (value == null && binding.hasVariable(name)) {
        value = binding.getVariable(name)
    }
    value?.toString()
}

def db = setting('db') ?: 'TheTVDB'
def namesFile = setting('names')
def outFile = setting('out')
if (!namesFile || !outFile) {
    System.err.println('lookup: give --def names=FILE out=FILE')
    return
}

def locale = Locale.ENGLISH
def service = null
def kind = db.toLowerCase()
try {
    switch (kind) {
        case 'thetvdb':        service = net.filebot.WebServices.TheTVDB; break
        case 'themoviedb':     service = net.filebot.WebServices.TheMovieDB; break
        case 'themoviedb::tv': service = net.filebot.WebServices.TheMovieDB_TV; break
        case 'anidb':          service = net.filebot.WebServices.AniDB; break
    }
} catch (e) {
    System.err.println("lookup: this FileBot has no $db to search: $e")
}

def clean = { value -> (value == null ? '' : value.toString()).replaceAll(/[\t\r\n]+/, ' ').trim() }

def search = { String name ->
    kind == 'themoviedb' ? service.searchMovie(name, locale) : service.search(name, locale)
}

// The year first aired and the network: a movie has a year of its own; a series has them
// in its series info, which takes a request of its own.
def details = { result ->
    def year = ''
    def network = ''
    try { year = clean(result.year) } catch (ignored) { }
    if (kind != 'themoviedb') {
        def info = null
        try { info = service.getSeriesInfo(result, locale) } catch (ignored) { }
        if (info == null) {
            try { info = service.getSeriesInfo(result.id as int, locale) } catch (ignored) { }
        }
        if (info != null) {
            try { year = clean(info.startDate?.year) ?: year } catch (ignored) { }
            try { network = clean(info.network) } catch (ignored) { }
        }
    }
    [year, network]
}

// Is this result the candidate called `name`? The same name in any case, or for a name
// FileBot gave a year to ("My Dress-Up Darling (2024)"), the same name without it.
def isCandidate = { String name, result ->
    def found = clean(result.name ?: result.toString()).toLowerCase()
    def wanted = name.toLowerCase()
    def dated = (wanted =~ /^(.+?) \((\d{4})\)$/)
    found == wanted || (dated.matches() && found == dated.group(1))
}

if (service == null) {
    System.err.println("lookup: can't look up IDs in $db")
    return
}

new File(outFile).withWriter('UTF-8') { out ->
    new File(namesFile).readLines('UTF-8').collect { it.trim() }.findAll { it }.unique().each { name ->
        try {
            search(name).findAll { isCandidate(name, it) }.each { result ->
                def (year, network) = details(result)
                out << [name, result.id, result.name ?: result.toString(), year, network].collect(clean).join('\t') << '\n'
            }
        } catch (e) {
            System.err.println("lookup: couldn't search $db for \"$name\": ${e.message}")
        }
    }
}
