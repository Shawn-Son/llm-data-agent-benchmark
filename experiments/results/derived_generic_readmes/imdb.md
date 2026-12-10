DERIVED TABLES (database derived_db in db_config.yaml, SQLite file derived/derived.sqlite). They were computed from this dataset alone, before any question was read, by programs that were checked on the data. Each maps a value of a source column to what was read from it. They can be wrong where the program is: check what you use.
- key_canonical(source_column, form, source_value, key): key columns whose values are written in several ways, each read in a canonical form. Two columns join on equal key (filter each side on its source_column and form). Forms:
    'as written': movie_companies.company_id, movie_info_idx.info, movie_link.movie_id, person_info.id
    'the digits as an integer': cast_info.person_id, info_type.id, movie_keyword.keyword_id
    'the part after the last separator': company_name.id, keyword.id, movie_companies.id, movie_info.info_type_id
  Joins this pairs better than the values as written (keys that pair; as written):
    cast_info.person_id = person_info.id (79781; 0); company_name.id = movie_companies.company_id (199998; 0); info_type.id = movie_info.info_type_id (71; 0); info_type.id = movie_info_idx.info (113; 0); keyword.id = movie_keyword.keyword_id (54593; 0); movie_companies.id = movie_link.movie_id (6411; 0)
