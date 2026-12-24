int linear_search(int a[], int n, int key)
{
  int i;
  {
    i = 0;
    while (i < n)
    {
      if (a[i] == key)
        return i;
      i++;
    }

  }
  return -1;
}


